"""LangGraph analytics assistant: router -> tools -> answer, with conversation memory.

Tools: sql_tool (text-to-SQL, read-only), forecast_tool, review_rag_tool, product_lookup_tool.
LLM calls per question are kept small: 1 for routing, 1 more only if SQL is needed (to write it)
and 1 to explain SQL results. Forecasts, lookups and RAG answers need no extra answer-writing call.
"""

import json
import re
import uuid
from functools import lru_cache
from typing import Annotated, Any, TypedDict

import pandas as pd
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from src import config, llm, transform

MAX_ROWS = 200
CATEGORY_ALIASES = {"beauty": "All_Beauty", "fashion": "Amazon_Fashion"}

SCHEMA = """DuckDB tables (read-only):
products(parent_asin, title, category, main_category, brand, price DOUBLE nullable, average_rating, rating_number,
         description, features, categories, main_image_url, all_image_urls, review_count)
reviews(review_id, parent_asin, user_id, rating, title, text, helpful_vote, verified_purchase BOOLEAN, timestamp TIMESTAMP)
product_weekly(parent_asin, week DATE, review_count, avg_rating)
category_weekly(category, week DATE, review_count, avg_rating)
product_sentiment(parent_asin, n_scored, pct_positive, pct_negative, sentiment_score, source)  -- may not exist
category values: 'All_Beauty', 'Amazon_Fashion'. Reviews span 1996-2023."""

SQL_EXAMPLES = """Example 1 - top brands by average rating with many reviews:
SELECT p.brand, round(avg(r.rating), 2) AS avg_rating, count(*) AS reviews
FROM reviews r JOIN products p USING (parent_asin)
WHERE p.category = 'All_Beauty' AND p.brand IS NOT NULL
GROUP BY p.brand HAVING count(*) > 500 ORDER BY avg_rating DESC LIMIT 5

Example 2 - monthly review volume:
SELECT date_trunc('month', week) AS month, sum(review_count) AS reviews
FROM category_weekly WHERE category = 'Amazon_Fashion' GROUP BY 1 ORDER BY 1

Example 3 - most reviewed products that have a price:
SELECT parent_asin, title, brand, price, average_rating, review_count
FROM products WHERE price IS NOT NULL ORDER BY review_count DESC LIMIT 10"""

# ---------------------------------------------------------------- SQL guard
_BLOCKED = re.compile(
    r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|pragma|install|load|export|import|call|set|"
    r"truncate|vacuum|checkpoint|execute|begin|commit|rollback)\b"
    r"|\b(read_\w+|glob|parquet_scan|json_scan|csv_scan|sniff_csv|duckdb_\w+|pragma_\w+|query|getenv)\s*\(",
    re.IGNORECASE,
)


class SQLGuardError(ValueError):
    """Raised when generated SQL is not a safe single SELECT."""


def guard_sql(sql: str, max_rows: int = MAX_ROWS) -> str:
    """Return `sql` if it is one read-only SELECT/WITH query, capped at `max_rows`; else raise SQLGuardError."""
    s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    s = re.sub(r"--[^\n]*", " ", s).strip().rstrip(";").strip()
    if not s:
        raise SQLGuardError("Empty query.")
    if ";" in s:
        raise SQLGuardError("Only a single statement is allowed.")
    if not re.match(r"(select|with)\b", s, re.IGNORECASE):
        raise SQLGuardError("Only SELECT queries are allowed.")
    without_strings = re.sub(r"'(?:[^']|'')*'", "''", s)
    hit = _BLOCKED.search(without_strings)
    if hit:
        raise SQLGuardError(f"Blocked keyword or function: {hit.group(0).strip()!r}")
    m = re.search(r"\blimit\s+(\d+)\s*$", s, re.IGNORECASE)
    if m:
        return s[: m.start()] + f"LIMIT {min(int(m.group(1)), max_rows)}"
    return f"{s} LIMIT {max_rows}"


def _records(df: pd.DataFrame) -> list[dict]:
    """JSON-safe rows (dates become strings)."""
    return json.loads(df.to_json(orient="records", date_format="iso"))


# ---------------------------------------------------------------- tools
def sql_tool(question: str) -> dict:
    """Text-to-SQL over DuckDB. Generates SQL with the LLM, guards it, runs it read-only, retries once on error."""
    prompt = f"{SCHEMA}\n\n{SQL_EXAMPLES}\n\nQuestion: {question}\nReturn ONLY the SQL query, no explanation."
    system = "You write one DuckDB SELECT query. Output raw SQL only, no markdown fences."
    sql, error = "", ""
    for attempt in range(2):
        if attempt == 0:
            reply = llm.generate(prompt, system=system)
        else:
            reply = llm.generate(
                f"{prompt}\n\nYour previous query:\n{sql}\nfailed with:\n{error}\nFix it and return only the SQL.",
                system=system,
            )
        sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", reply.strip(), flags=re.IGNORECASE)
        try:
            safe = guard_sql(sql)
            con = transform.connect(read_only=True)
            try:
                df = con.execute(safe).df()
            finally:
                con.close()
            return {"tool": "sql", "ok": True, "sql": safe, "rows": _records(df)}
        except Exception as e:  # SQL error or guard rejection: show the model what went wrong
            error = str(e)
    return {"tool": "sql", "ok": False, "sql": sql, "error": error, "rows": []}


def _resolve_target(target: str) -> str:
    """Map 'beauty' / 'All_Beauty' / an ASIN to what forecast() accepts."""
    t = target.strip()
    for alias, cat in CATEGORY_ALIASES.items():
        if t in config.CATEGORIES:
            return t
        if alias in t.lower():
            return cat
    return t


def forecast_tool(target: str, weeks: int = 8) -> dict:
    """Forecast weekly review count (demand proxy) for a category or ASIN."""
    from app.components import charts
    from src import forecast

    target = _resolve_target(target)
    weeks = max(1, min(int(weeks), 26))
    try:
        hist, fc = forecast.history(target), forecast.forecast(target, weeks)
    except Exception as e:
        return {"tool": "forecast", "ok": False, "error": str(e), "target": target}
    total, recent = fc["yhat"].sum(), hist["y"].tail(weeks).sum()
    change = (total / recent - 1) * 100 if recent > 0 else float("nan")
    text = (
        f"**Forecast for `{target}` - next {weeks} weeks** (demand proxy = weekly review count): "
        f"about **{total:,.0f}** reviews (80% interval per week shown in the chart), "
        + (f"{change:+.0f}% vs the previous {weeks} weeks." if change == change else "no recent history to compare.")
    )
    fig = charts.forecast_figure(hist, fc, f"{target}: {weeks}-week forecast")
    table = fc.assign(week=fc["week"].dt.strftime("%Y-%m-%d")).round(1)
    return {"tool": "forecast", "ok": True, "target": target, "text": text, "rows": _records(table), "chart": fig.to_json()}


def review_rag_tool(question: str, asin: str | None = None) -> dict:
    """Answer from review text with citations."""
    from src import rag

    try:
        res = rag.ask_reviews(question, asin or None)
    except Exception as e:
        return {"tool": "rag", "ok": False, "error": str(e)}
    return {"tool": "rag", "ok": True, "asin": asin, **res}


def product_lookup_tool(query: str, limit: int = 8) -> dict:
    """Find products by name/brand words. Returns ASINs ordered by review count."""
    words = [w for w in re.findall(r"[A-Za-z0-9']+", query) if len(w) > 1][:6]
    if not words:
        return {"tool": "lookup", "ok": False, "error": "Empty search.", "rows": []}
    cond = " AND ".join("(lower(title) LIKE ? OR lower(coalesce(brand, '')) LIKE ?)" for _ in words)
    params = [p for w in words for p in (f"%{w.lower()}%",) * 2]
    con = transform.connect()
    df = con.execute(
        f"SELECT parent_asin, title, brand, price, average_rating, review_count FROM products "
        f"WHERE {cond} ORDER BY review_count DESC LIMIT {int(limit)}",
        params,
    ).df()
    con.close()
    return {"tool": "lookup", "ok": True, "rows": _records(df)}


# ---------------------------------------------------------------- graph
class AgentState(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    plan: list[dict]
    results: list[dict]
    markdown: str
    chart: str | None
    asins: list[str]
    sql: list[str]
    sources: list[dict]


ROUTER_SYSTEM = "You are the router of an e-commerce analytics assistant. Reply with JSON only."
ROUTER_PROMPT = """Tools:
- sql: any question answerable by counting/aggregating the data (rankings, averages, trends, comparisons). args: {{"question": "..."}}
- forecast: demand forecast. args: {{"target": "All_Beauty" | "Amazon_Fashion" | "<ASIN>" | "$lookup", "weeks": 8}}
- rag: what reviewers say about something (complaints, praise, opinions). args: {{"question": "...", "asin": "<ASIN>" | "$lookup" | null}}
- lookup: find products by name or brand. args: {{"query": "..."}}
- none: greetings or questions about this assistant.

Rules: if the user names a product (not an ASIN) for forecast/rag, first add a lookup step, then use "$lookup" as the asin/target.
Use at most 2 steps. Use the conversation to resolve follow-ups ("it", "that product").

Conversation so far:
{history}

New question: {question}

Reply: {{"steps": [{{"tool": "...", "args": {{...}}}}]}}   (use {{"steps": []}} for none)"""


def _history_text(messages: list, n: int = 6) -> str:
    """The last few turns as plain text for prompts."""
    lines = []
    for m in messages[-n:]:
        role = "User" if isinstance(m, HumanMessage) else "Assistant"
        lines.append(f"{role}: {str(m.content)[:400]}")
    return "\n".join(lines) or "(none)"


def router_node(state: AgentState) -> dict:
    """Decide which tools to run. Resets the per-turn fields."""
    msgs = state["messages"]
    question = str(msgs[-1].content)
    reply = llm.generate(
        ROUTER_PROMPT.format(history=_history_text(msgs[:-1]), question=question), system=ROUTER_SYSTEM
    )
    try:
        steps = llm.extract_json(reply).get("steps", [])
        plan = [s for s in steps if s.get("tool") in ("sql", "forecast", "rag", "lookup")][:2]
    except Exception:
        plan = [{"tool": "sql", "args": {"question": question}}]  # safe default: try the data
    return {"plan": plan, "results": [], "markdown": "", "chart": None, "asins": [], "sql": [], "sources": []}


def tools_node(state: AgentState) -> dict:
    """Run the planned tools in order, passing the first looked-up ASIN to later steps."""
    results: list[dict] = []
    found: str | None = None
    for step in state["plan"]:
        tool, args = step["tool"], dict(step.get("args") or {})
        try:
            for key in ("asin", "target"):
                if args.get(key) == "$lookup":
                    args[key] = found
            if tool == "sql":
                res = sql_tool(str(args.get("question", "")))
            elif tool == "forecast":
                if not args.get("target"):
                    res = {"tool": "forecast", "ok": False, "error": "No product or category found to forecast."}
                else:
                    res = forecast_tool(str(args["target"]), int(args.get("weeks", 8) or 8))
            elif tool == "rag":
                res = review_rag_tool(str(args.get("question", "")), args.get("asin"))
            else:
                res = product_lookup_tool(str(args.get("query", "")))
                if res["ok"] and res["rows"]:
                    found = res["rows"][0]["parent_asin"]
        except Exception as e:  # keep the graph alive; the answer node reports the failure
            res = {"tool": tool, "ok": False, "error": f"{type(e).__name__}: {e}"}
        results.append(res)
    return {"results": results}


def _rows_to_asins(rows: list[dict], limit: int = 8) -> list[str]:
    """ASINs found in a result table."""
    return [r["parent_asin"] for r in rows if r.get("parent_asin")][:limit]


def answer_node(state: AgentState) -> dict:
    """Compose the markdown answer, optional chart (plotly JSON) and product ASINs."""
    from app.components import charts

    msgs, results = state["messages"], state.get("results", [])
    question = str(msgs[-1].content)
    parts: list[str] = []
    chart: str | None = None
    asins: list[str] = []
    sqls: list[str] = []
    sources: list[dict] = []

    if not results:
        reply = llm.generate(
            f"Conversation:\n{_history_text(msgs)}\n\nAnswer briefly. You are ShopMind, an assistant that analyses "
            "Amazon Beauty and Fashion product data: SQL analytics, demand forecasts and review Q&A.",
            system="Friendly, concise e-commerce analytics assistant.",
        )
        parts.append(reply.strip())

    last = len(results) - 1
    for i, res in enumerate(results):
        tool = res["tool"]
        if not res.get("ok"):
            parts.append(f"**{tool} failed:** {res.get('error', 'unknown error')}")
            if res.get("sql"):
                sqls.append(res["sql"])
            continue
        if tool == "sql":
            sqls.append(res["sql"])
            rows = res["rows"]
            df = pd.DataFrame(rows)
            asins += _rows_to_asins(rows)
            if df.empty:
                parts.append("The query ran but returned no rows.")
                continue
            fig = charts.auto_chart(df)
            chart = chart or (fig.to_json() if fig else None)
            summary = llm.generate(
                f"Question: {question}\nSQL result (first rows):\n{df.head(20).to_csv(index=False)}\n"
                "Write a short markdown answer (max 4 sentences) that states the key numbers. Do not mention SQL.",
                system="You explain analytics query results precisely using only the data shown.",
            )
            parts.append(summary.strip())
        elif tool == "forecast":
            parts.append(res["text"])
            chart = chart or res["chart"]
        elif tool == "rag":
            parts.append(res["answer"] + (f"\n\n*Evidence strength: {res['strength']}.*" if res.get("strength") else ""))
            sources += res.get("sources", [])
            if res.get("asin"):
                asins.append(res["asin"])
        elif tool == "lookup":
            rows = res["rows"]
            asins += _rows_to_asins(rows)
            if i == last:
                if rows:
                    parts.append("**Matching products** (most reviewed first):\n" + "\n".join(
                        f"- {r['title'][:90]} - {r.get('brand') or 'unknown brand'} (`{r['parent_asin']}`)" for r in rows))
                else:
                    parts.append("I couldn't find a product matching that name.")
    markdown = "\n\n".join(parts) or "I couldn't produce an answer for that."
    asins = list(dict.fromkeys(asins))[:8]
    return {
        "markdown": markdown, "chart": chart, "asins": asins, "sql": sqls, "sources": sources,
        "messages": [AIMessage(content=markdown)],
    }


def _after_router(state: AgentState) -> str:
    """Skip the tools node when the router chose no tool."""
    return "tools" if state.get("plan") else "answer"


@lru_cache(maxsize=1)
def get_graph() -> Any:
    """Compile the graph once; MemorySaver keeps one conversation per thread_id."""
    g = StateGraph(AgentState)
    g.add_node("router", router_node)
    g.add_node("tools", tools_node)
    g.add_node("answer", answer_node)
    g.add_edge(START, "router")
    g.add_conditional_edges("router", _after_router, {"tools": "tools", "answer": "answer"})
    g.add_edge("tools", "answer")
    g.add_edge("answer", END)
    return g.compile(checkpointer=MemorySaver())


def new_thread_id() -> str:
    """A fresh conversation id."""
    return uuid.uuid4().hex


def ask(question: str, thread_id: str = "default") -> dict:
    """Run one turn. Returns {markdown, chart (plotly JSON or None), asins, sql, sources}."""
    out = get_graph().invoke(
        {"messages": [HumanMessage(content=question)]}, config={"configurable": {"thread_id": thread_id}}
    )
    return {k: out.get(k) for k in ("markdown", "chart", "asins", "sql", "sources")}


if __name__ == "__main__":
    import sys

    print(json.dumps(ask(" ".join(sys.argv[1:]) or "Which category has more reviews?"), indent=2)[:3000])
