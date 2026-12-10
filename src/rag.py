"""Retrieval-augmented Q&A over review text.

Each review (truncated) is one chunk. Chunks from the most-reviewed products are embedded
with all-MiniLM-L6-v2 on CPU (cached in resumable parts), stored in a FAISS inner-product
index (cosine, since vectors are normalised) plus a metadata Parquet. `ask_reviews` retrieves
the top-k reviews and has the LLM answer with [n] citations, or say the evidence is weak.
"""

import re
import sys
from functools import lru_cache

import numpy as np
import pandas as pd
from tqdm import tqdm

from src import config, llm, transform

CHUNK_CHARS = 700
EMBED_BATCH = 64
PART_SIZE = 8_000
PARTS_DIR = config.CACHE_DIR / "embedding_parts"
MIN_BEST = 0.25  # below this nothing relevant was found: do not call the LLM
GOOD_HIT = 0.40  # a hit at least this similar counts as real evidence
# Similarity alone cannot find complaints (happy reviews match too), so these use the star rating.
COMPLAINT = re.compile(r"\b(complain|problem|issue|dislike|downside|disappoint|negative|cons\b)", re.IGNORECASE)


@lru_cache(maxsize=1)
def _embedder():
    """Load the sentence-transformers model once (CPU)."""
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(config.EMBED_MODEL, device="cpu")


def embed(texts: list[str]) -> np.ndarray:
    """Normalised float32 embeddings, shape (n, 384)."""
    vecs = _embedder().encode(
        texts, batch_size=EMBED_BATCH, normalize_embeddings=True, show_progress_bar=False, convert_to_numpy=True
    )
    return vecs.astype("float32")


def select_chunks() -> pd.DataFrame:
    """Reviews to index: top products by review count, most helpful reviews first."""
    con = transform.connect()
    df = con.execute(
        f"""
        WITH top AS (
          SELECT parent_asin FROM products ORDER BY review_count DESC LIMIT {config.RAG_TOP_PRODUCTS}
        ), ranked AS (
          SELECT r.review_id, r.parent_asin, r.rating, r.title, left(r.text, {CHUNK_CHARS}) AS text, r.helpful_vote,
                 row_number() OVER (PARTITION BY r.parent_asin
                                    ORDER BY r.helpful_vote DESC, length(r.text) DESC) AS rn
          FROM reviews r WHERE r.parent_asin IN (SELECT parent_asin FROM top) AND length(r.text) >= 40
        )
        SELECT review_id, parent_asin, rating, title, text, helpful_vote FROM ranked
        WHERE rn <= {config.RAG_MAX_REVIEWS_PER_PRODUCT} ORDER BY parent_asin, rn
        """
    ).df()
    con.close()
    return df


def build_index(force: bool = False) -> None:
    """Embed chunks (resumable, cached) and write the FAISS index + metadata Parquet."""
    import faiss

    if config.FAISS_INDEX.exists() and config.RAG_META_PQ.exists() and not force:
        print("RAG index already built.")
        return
    config.ensure_dirs()
    PARTS_DIR.mkdir(parents=True, exist_ok=True)
    meta = select_chunks()
    print(f"Embedding {len(meta):,} review chunks from {meta['parent_asin'].nunique():,} products ...")
    texts = (meta["title"].fillna("") + ". " + meta["text"]).tolist()
    parts = []
    for k, start in enumerate(tqdm(range(0, len(texts), PART_SIZE), desc="embedding parts")):
        f = PARTS_DIR / f"part_{k:04d}.npy"
        if f.exists():
            parts.append(np.load(f))
            continue
        vecs = embed(texts[start : start + PART_SIZE])
        np.save(f, vecs)
        parts.append(vecs)
    vectors = np.vstack(parts)
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    faiss.write_index(index, str(config.FAISS_INDEX))
    meta.to_parquet(config.RAG_META_PQ, index=False)
    print(f"Index: {index.ntotal:,} vectors -> {config.FAISS_INDEX.name}")


@lru_cache(maxsize=1)
def _load():
    """Load the FAISS index and metadata (building them first if missing)."""
    import faiss

    if not config.FAISS_INDEX.exists():
        build_index()
    return faiss.read_index(str(config.FAISS_INDEX)), pd.read_parquet(config.RAG_META_PQ)


def retrieve(question: str, asin: str | None = None, k: int = 8) -> pd.DataFrame:
    """Top-k most similar review chunks (optionally one product only) with a `score` column."""
    import faiss

    index, meta = _load()
    q = embed([question])
    if asin is None:
        scores, ids = index.search(q, k)
        ids, scores = ids[0], scores[0]
    else:
        subset = np.flatnonzero((meta["parent_asin"] == asin).to_numpy()).astype("int64")
        if len(subset):
            params = faiss.SearchParameters()
            params.sel = faiss.IDSelectorBatch(subset)
            scores, ids = index.search(q, k, params=params)
            ids, scores = ids[0], scores[0]
        else:  # product not in the pre-built index: embed its reviews on the fly
            adhoc = _adhoc_reviews(asin)
            if adhoc.empty:
                return adhoc.assign(score=[])
            vecs = embed((adhoc["title"].fillna("") + ". " + adhoc["text"]).tolist())
            sims = vecs @ q[0]
            top = np.argsort(-sims)[:k]
            return adhoc.iloc[top].assign(score=sims[top]).reset_index(drop=True)
    keep = ids >= 0
    return meta.iloc[ids[keep]].assign(score=scores[keep]).reset_index(drop=True)


def _adhoc_reviews(asin: str, limit: int = 60) -> pd.DataFrame:
    """Reviews of one product read straight from DuckDB (for products outside the index)."""
    con = transform.connect()
    df = con.execute(
        f"""SELECT review_id, parent_asin, rating, title, left(text, {CHUNK_CHARS}) AS text, helpful_vote
            FROM reviews WHERE parent_asin = ? AND length(text) >= 40
            ORDER BY helpful_vote DESC LIMIT {limit}""",
        [asin],
    ).df()
    con.close()
    return df


def evidence_strength(scores: list[float]) -> str:
    """'none' | 'weak' | 'good' from the similarity scores of the retrieved reviews."""
    if not scores or max(scores) < MIN_BEST:
        return "none"
    return "good" if sum(s >= GOOD_HIT for s in scores) >= 3 else "weak"


ANSWER_SYSTEM = (
    "You answer questions about products using ONLY the numbered customer reviews provided. "
    "Cite sources inline like [1] or [2][3]. If the reviews do not contain enough information, say so plainly. "
    "Never invent facts. Be concise (under 150 words)."
)


def ask_reviews(question: str, asin: str | None = None, k: int = 8) -> dict:
    """Answer a question from reviews. Returns {answer, strength, sources:[{ref, review_id, parent_asin, rating, snippet, score}]}."""
    hits = retrieve(question, asin, k)
    low_rated = hits.iloc[:0]
    if asin and COMPLAINT.search(question):
        pool = retrieve(question, asin, 200)
        low_rated = pool[pool["rating"] <= 3].head(k) if len(pool) else pool
    if len(low_rated):
        hits = low_rated.reset_index(drop=True)
        strength = "good" if len(hits) >= 3 else "weak"
    else:
        strength = evidence_strength(hits["score"].tolist() if len(hits) else [])
    sources = [
        {
            "ref": i + 1,
            "review_id": int(r.review_id),
            "parent_asin": r.parent_asin,
            "rating": float(r.rating),
            "snippet": (r.text[:240] + "...") if len(r.text) > 240 else r.text,
            "score": round(float(r.score), 3),
        }
        for i, r in enumerate(hits.itertuples())
    ]
    if strength == "none":
        return {
            "answer": "I couldn't find reviews relevant to that question, so I can't answer it from the evidence.",
            "strength": strength,
            "sources": sources,
        }
    block = "\n".join(f"[{s['ref']}] ({int(s['rating'])}★) {s['snippet']}" for s in sources)
    note = "The retrieved evidence is weak; say so in your answer.\n" if strength == "weak" else ""
    reply = llm.generate(f"{note}Reviews:\n{block}\n\nQuestion: {question}", system=ANSWER_SYSTEM)
    return {"answer": reply.strip(), "strength": strength, "sources": sources}


if __name__ == "__main__":
    build_index(force="--force" in sys.argv)
