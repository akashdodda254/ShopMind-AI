"""Review sentiment (small transformer on CPU) and on-demand Gemini review summaries.

Scores a stratified sample of reviews (proportional by category x star rating), in resumable
chunks cached to Parquet. Per-product sentiment uses the model where enough reviews were
scored, otherwise a star-rating proxy (flagged in the `source` column).
"""

import json
import os
import re
import sys

import numpy as np
import pandas as pd
from tqdm import tqdm

from src import config, llm, transform

MAX_LEN = 128  # tokens; most reviews are short and this keeps CPU scoring fast
BATCH = 32
CHUNK = 2_000
MIN_SCORED = 3  # scored reviews needed before a product uses model sentiment
PARTS_DIR = config.CACHE_DIR / "sentiment_parts"

ASPECTS = {
    "quality": r"quality|material|fabric|durab|cheap|well made|poorly made|flimsy|texture|scent|smell",
    "value": r"price|worth|money|expensive|overpriced|value|bargain|affordable",
    "fit_size": r"\bfit|\bsize|too small|too big|too large|too tight|too loose|runs small|runs large|true to size",
    "delivery": r"ship|deliver|arrived|packag|box|came late|on time",
}


def sample_reviews(n: int = config.SENTIMENT_SAMPLE, seed: int = 42) -> pd.DataFrame:
    """Stratified sample: the same fraction from every (category, star rating) group."""
    con = transform.connect()
    df = con.execute(
        f"""
        WITH r AS (
          SELECT r.review_id, r.parent_asin, r.rating, p.category,
                 left(coalesce(r.title, '') || '. ' || r.text, 700) AS txt
          FROM reviews r JOIN products p USING (parent_asin)
          WHERE length(r.text) >= 15
        ), ranked AS (
          SELECT *, count(*) OVER (PARTITION BY category, rating) AS grp,
                 row_number() OVER (PARTITION BY category, rating ORDER BY hash(review_id + {seed})) AS rn,
                 count(*) OVER () AS total
          FROM r
        )
        SELECT review_id, parent_asin, rating, category, txt FROM ranked
        WHERE rn <= ceil(grp * {n} / total::DOUBLE)
        """
    ).df()
    con.close()
    return df


def _load_model():
    """Load tokenizer + model once (CPU)."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    torch.set_num_threads(os.cpu_count() or 4)
    tok = AutoTokenizer.from_pretrained(config.SENTIMENT_MODEL)
    model = AutoModelForSequenceClassification.from_pretrained(config.SENTIMENT_MODEL).eval()
    return tok, model, torch


def _score_texts(texts: list[str], tok, model, torch) -> np.ndarray:
    """P(positive) for each text; batches are length-sorted so padding stays small."""
    order = np.argsort([len(t) for t in texts])
    out = np.zeros(len(texts), dtype=np.float32)
    for i in range(0, len(texts), BATCH):
        idx = order[i : i + BATCH]
        enc = tok([texts[j] for j in idx], truncation=True, max_length=MAX_LEN, padding=True, return_tensors="pt")
        with torch.inference_mode():
            probs = torch.softmax(model(**enc).logits, dim=-1)[:, 1]  # label 1 = POSITIVE for SST-2 models
        out[idx] = probs.numpy()
    return out


def score_reviews(n: int = config.SENTIMENT_SAMPLE, force: bool = False) -> pd.DataFrame:
    """Score the sample and cache it. Resumable: finished chunks are never recomputed."""
    if config.SENTIMENT_SCORES_PQ.exists() and not force:
        return pd.read_parquet(config.SENTIMENT_SCORES_PQ)
    config.ensure_dirs()
    PARTS_DIR.mkdir(parents=True, exist_ok=True)
    sample = sample_reviews(n)
    print(f"Scoring {len(sample):,} reviews with {config.SENTIMENT_MODEL} on CPU ...")
    tok = model = torch = None
    parts = []
    for k, start in enumerate(tqdm(range(0, len(sample), CHUNK), desc="chunks")):
        part_file = PARTS_DIR / f"part_{k:04d}.parquet"
        if part_file.exists():
            parts.append(pd.read_parquet(part_file))
            continue
        if model is None:
            tok, model, torch = _load_model()
        chunk = sample.iloc[start : start + CHUNK].copy()
        chunk["p_pos"] = _score_texts(chunk["txt"].tolist(), tok, model, torch)
        chunk = chunk.drop(columns="txt")
        chunk.to_parquet(part_file, index=False)
        parts.append(chunk)
    scores = pd.concat(parts, ignore_index=True)
    scores["label"] = np.where(scores["p_pos"] >= 0.5, "POSITIVE", "NEGATIVE")
    scores["score"] = 2 * scores["p_pos"] - 1  # -1 (very negative) .. +1 (very positive)
    scores.to_parquet(config.SENTIMENT_SCORES_PQ, index=False)
    return scores


def confusion_matrix(scores: pd.DataFrame | None = None) -> pd.DataFrame:
    """Rows = star rating, columns = model label, values = % of that star rating."""
    scores = score_reviews() if scores is None else scores
    ct = pd.crosstab(scores["rating"].round().astype(int), scores["label"], normalize="index") * 100
    return ct.round(1)


def agreement(scores: pd.DataFrame | None = None) -> float:
    """% of clear-cut reviews (>=4 stars or <=2 stars) where the model agrees with the stars."""
    scores = score_reviews() if scores is None else scores
    clear = scores[(scores["rating"] >= 4) | (scores["rating"] <= 2)]
    return float(((clear["rating"] >= 4) == (clear["label"] == "POSITIVE")).mean() * 100)


def product_sentiment(force: bool = False) -> pd.DataFrame:
    """Per product: n_scored, pct_positive, pct_negative, sentiment_score, source ('model' | 'stars')."""
    if config.SENTIMENT_PRODUCT_PQ.exists() and not force:
        return pd.read_parquet(config.SENTIMENT_PRODUCT_PQ)
    scores = score_reviews()
    model_agg = scores.groupby("parent_asin").agg(
        n_scored=("score", "size"),
        pct_positive=("label", lambda s: (s == "POSITIVE").mean() * 100),
        pct_negative=("label", lambda s: (s == "NEGATIVE").mean() * 100),
        sentiment_score=("score", "mean"),
    )
    con = transform.connect()
    proxy = con.execute(
        """
        SELECT parent_asin, 0 AS n_scored,
               100.0 * avg((rating >= 4)::INT) AS pct_positive,
               100.0 * avg((rating <= 2)::INT) AS pct_negative,
               (avg((rating >= 4)::INT) - avg((rating <= 2)::INT)) AS sentiment_score
        FROM reviews GROUP BY 1
        """
    ).df().set_index("parent_asin")
    con.close()
    use_model = model_agg[model_agg["n_scored"] >= MIN_SCORED]
    out = pd.concat(
        [
            use_model.assign(source="model"),
            proxy.drop(index=use_model.index).assign(source="stars"),  # star-based fallback
        ]
    )
    out["n_scored"] = out["n_scored"].astype(int)
    out = out.reset_index()
    out.to_parquet(config.SENTIMENT_PRODUCT_PQ, index=False)
    transform.create_views()  # expose product_sentiment to SQL
    return out


def aspect_breakdown(category: str | None = None) -> pd.DataFrame:
    """Average model sentiment of scored reviews that mention each aspect (keyword match)."""
    scores = score_reviews()
    con = transform.connect()
    con.register("scored", scores[["review_id", "score", "category"]])
    frames = []
    for aspect, pattern in ASPECTS.items():
        where = "AND s.category = ?" if category else ""
        params = [pattern] + ([category] if category else [])
        row = con.execute(
            f"""
            SELECT count(*) AS mentions, avg(s.score) AS sentiment
            FROM scored s JOIN reviews r USING (review_id)
            WHERE regexp_matches(lower(r.text), ?) {where}
            """,
            params,
        ).fetchone()
        frames.append({"aspect": aspect, "mentions": row[0], "sentiment": row[1]})
    con.close()
    return pd.DataFrame(frames)


# ---------------------------------------------------------------- Gemini summary (on demand)
SUMMARY_SYSTEM = (
    "You analyse customer reviews for an e-commerce analytics tool. Use ONLY the reviews provided. "
    "Reply with a single JSON object and nothing else."
)
SUMMARY_PROMPT = """Product: {title}

Customer reviews (stars | text):
{reviews}

Return JSON with exactly this shape:
{{"pros": ["..."], "cons": ["..."], "verdict": "one or two sentences",
  "aspects": {{"quality": {{"sentiment": "positive|negative|mixed|not_mentioned", "note": "short"}},
               "value": {{...}}, "fit_size": {{...}}, "delivery": {{...}}}}}}
Give 3-5 pros and 3-5 cons, each under 12 words. Use "not_mentioned" if reviews do not cover an aspect."""


def _summary_path(asin: str):
    """Cache file for one product's summary."""
    return config.SUMMARY_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '', asin)}.json"


def _pick_reviews(asin: str, limit: int = 30) -> tuple[str, list[tuple[float, str]]]:
    """Title plus a mix of the most helpful, lowest- and highest-rated reviews."""
    con = transform.connect()
    title = con.execute("SELECT title FROM products WHERE parent_asin = ?", [asin]).fetchone()
    rows = con.execute(
        """
        SELECT rating, left(coalesce(title, '') || ': ' || text, 450) FROM (
          (SELECT * FROM reviews WHERE parent_asin = ? ORDER BY helpful_vote DESC LIMIT 12)
          UNION (SELECT * FROM reviews WHERE parent_asin = ? ORDER BY rating ASC, helpful_vote DESC LIMIT 9)
          UNION (SELECT * FROM reviews WHERE parent_asin = ? ORDER BY rating DESC, helpful_vote DESC LIMIT 9)
        ) LIMIT ?
        """,
        [asin, asin, asin, limit],
    ).fetchall()
    con.close()
    if not title:
        raise ValueError(f"Unknown product {asin!r}")
    return title[0], rows


def normalize_summary(data: dict) -> dict:
    """Make sure the summary has every expected key, whatever the model returned."""
    aspects = data.get("aspects") or {}
    return {
        "pros": [str(x) for x in data.get("pros", [])][:6],
        "cons": [str(x) for x in data.get("cons", [])][:6],
        "verdict": str(data.get("verdict", "")),
        "aspects": {
            a: {
                "sentiment": str((aspects.get(a) or {}).get("sentiment", "not_mentioned")),
                "note": str((aspects.get(a) or {}).get("note", "")),
            }
            for a in ("quality", "value", "fit_size", "delivery")
        },
    }


def summarize_product_reviews(asin: str, force: bool = False) -> dict:
    """AI summary {pros, cons, verdict, aspects}. One Gemini call per product, then cached as JSON."""
    path = _summary_path(asin)
    if path.exists() and not force:
        return json.loads(path.read_text(encoding="utf-8"))
    title, rows = _pick_reviews(asin)
    if not rows:
        raise ValueError(f"No reviews for {asin!r}")
    block = "\n".join(f"- {int(r)}★ | {t.replace(chr(10), ' ')}" for r, t in rows)
    reply = llm.generate(SUMMARY_PROMPT.format(title=title, reviews=block), system=SUMMARY_SYSTEM)
    summary = normalize_summary(llm.extract_json(reply))
    config.ensure_dirs()
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else config.SENTIMENT_SAMPLE
    sc = score_reviews(n, force="--force" in sys.argv)
    print(f"\nScored {len(sc):,} reviews. Agreement with stars (clear-cut reviews): {agreement(sc):.1f}%")
    print("\nStar rating vs model label (% of each star level)")
    print(confusion_matrix(sc).to_string())
    ps = product_sentiment(force=True)
    print(f"\nProduct sentiment rows: {len(ps):,} ({(ps['source'] == 'model').sum():,} from the model)")
