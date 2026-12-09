"""The SQL guard must only let a single read-only SELECT through."""

import pytest

from src.agent import SQLGuardError, guard_sql


@pytest.mark.parametrize("sql", [
    "SELECT * FROM products",
    "select brand, count(*) FROM products GROUP BY 1 ORDER BY 2 DESC",
    "WITH t AS (SELECT 1 AS a) SELECT * FROM t",
    "SELECT replace(title, 'a', 'b') FROM products",
    "SELECT * FROM products WHERE title LIKE '%drop table%'",  # keyword inside a string literal is fine
    "SELECT * FROM products;",
])
def test_allows_safe_selects(sql: str) -> None:
    assert guard_sql(sql).lower().startswith(("select", "with"))


@pytest.mark.parametrize("sql", [
    "DROP TABLE products",
    "DELETE FROM reviews",
    "INSERT INTO products VALUES (1)",
    "UPDATE products SET price = 0",
    "CREATE TABLE x AS SELECT 1",
    "SELECT 1; DROP TABLE products",
    "ATTACH 'x.db'",
    "COPY products TO 'out.csv'",
    "PRAGMA database_list",
    "SELECT * FROM read_csv('C:/secret.csv')",
    "SELECT * FROM read_parquet('x.parquet')",
    "SELECT * FROM glob('*')",
    "SET memory_limit='1GB'",
    "",
    "-- just a comment",
])
def test_blocks_unsafe_sql(sql: str) -> None:
    with pytest.raises(SQLGuardError):
        guard_sql(sql)


def test_blocks_comment_smuggling() -> None:
    with pytest.raises(SQLGuardError):
        guard_sql("SELECT 1 /* harmless */ ; DROP TABLE products -- bye")


def test_limit_is_added_and_capped() -> None:
    assert guard_sql("SELECT * FROM products").endswith("LIMIT 200")
    assert guard_sql("SELECT * FROM products LIMIT 5").endswith("LIMIT 5")
    assert guard_sql("SELECT * FROM products LIMIT 100000").endswith("LIMIT 200")


def test_sql_tool_retries_once_on_error(tiny_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """First reply has a bad column; the tool feeds the error back and runs the corrected query."""
    from src import agent, llm

    replies = iter(["SELECT nonexistent_col FROM products", "SELECT parent_asin FROM products ORDER BY 1"])
    prompts: list[str] = []

    def fake_generate(prompt: str, **_: object) -> str:
        prompts.append(prompt)
        return next(replies)

    monkeypatch.setattr(llm, "generate", fake_generate)
    res = agent.sql_tool("list products")
    assert res["ok"] and [r["parent_asin"] for r in res["rows"]] == ["P1", "P2", "P3"]
    assert "failed with" in prompts[1]  # the error message was sent back to the model


def test_sql_tool_gives_up_after_one_retry(tiny_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from src import agent, llm

    monkeypatch.setattr(llm, "generate", lambda *a, **k: "DROP TABLE products")
    res = agent.sql_tool("break it")
    assert not res["ok"] and "Only SELECT" in res["error"]
