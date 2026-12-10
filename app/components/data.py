"""Cached data access for the dashboard. Everything goes through one read-only DuckDB connection."""

import pandas as pd
import streamlit as st

from src import config, features, transform

PAGE_SIZE = 24
SORTS = {
    "Most reviewed": "p.review_count DESC",
    "Top rated": "p.average_rating DESC, p.review_count DESC",
    "Price: low to high": "p.price ASC NULLS LAST",
    "Price: high to low": "p.price DESC NULLS LAST",
}
SENTIMENTS = {"Any": None, "Positive (80%+)": "p.pct_positive >= 80", "Mixed (60-80%)": "p.pct_positive >= 60 AND p.pct_positive < 80",
              "Negative-leaning (<60%)": "p.pct_positive < 60"}
_ttl = 3600


def q(sql: str, params: list | None = None) -> pd.DataFrame:
    """Run a query on a short-lived read-only connection (so the pipeline can update the DB while the app runs)."""
    con = transform.connect(read_only=True)
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()


def has_sentiment() -> bool:
    """True once the sentiment step has produced product_sentiment."""
    return int(q("SELECT count(*) AS n FROM information_schema.tables WHERE table_name = 'product_sentiment'")["n"][0]) > 0


def products_sql() -> str:
    """A `products p` source with sentiment columns attached (NULL if sentiment is not built yet)."""
    if has_sentiment():
        return ("(SELECT p.*, s.pct_positive, s.pct_negative, s.sentiment_score, s.source AS sent_source "
                "FROM products p LEFT JOIN product_sentiment s USING (parent_asin))")
    return ("(SELECT p.*, CAST(NULL AS DOUBLE) AS pct_positive, CAST(NULL AS DOUBLE) AS pct_negative, "
            "CAST(NULL AS DOUBLE) AS sentiment_score, CAST(NULL AS VARCHAR) AS sent_source FROM products p)")


SELECT_COLS = ("p.parent_asin, p.title, p.brand, p.category, p.price, p.average_rating, p.review_count, "
               "p.main_image_url, p.pct_positive, p.sentiment_score")


# ------------------------------------------------------------------ overview
@st.cache_data(ttl=_ttl, show_spinner=False)
def kpis() -> dict:
    """Headline numbers plus last-12-months vs previous-12-months deltas."""
    cur, prev = "timestamp > mx.t - INTERVAL 365 DAY", "timestamp <= mx.t - INTERVAL 365 DAY AND timestamp > mx.t - INTERVAL 730 DAY"
    row = q(
        f"""
        WITH mx AS (SELECT max(timestamp) AS t FROM reviews)
        SELECT (SELECT count(*) FROM products) AS products, count(*) AS reviews, avg(rating) AS avg_rating,
               count(*) FILTER (WHERE {cur}) AS rev_cur, count(*) FILTER (WHERE {prev}) AS rev_prev,
               avg(rating) FILTER (WHERE {cur}) AS rat_cur, avg(rating) FILTER (WHERE {prev}) AS rat_prev,
               count(DISTINCT parent_asin) FILTER (WHERE {cur}) AS prod_cur,
               count(DISTINCT parent_asin) FILTER (WHERE {prev}) AS prod_prev,
               100 * avg((rating >= 4)::INT) AS pos_stars,
               100 * avg((rating >= 4)::INT) FILTER (WHERE {cur}) AS pos_cur_stars,
               100 * avg((rating >= 4)::INT) FILTER (WHERE {prev}) AS pos_prev_stars
        FROM reviews, mx
        """
    ).iloc[0].to_dict()
    row["pos"], row["pos_cur"], row["pos_prev"], row["pos_source"] = (
        row["pos_stars"], row["pos_cur_stars"], row["pos_prev_stars"], "4-5 star reviews")
    if config.SENTIMENT_SCORES_PQ.exists():  # prefer the transformer's verdict when it exists
        s = q(
            f"""
            WITH mx AS (SELECT max(timestamp) AS t FROM reviews), j AS (
              SELECT s.label, r.timestamp, mx.t FROM read_parquet('{config.SENTIMENT_SCORES_PQ.as_posix()}') s
              JOIN reviews r USING (review_id), mx)
            SELECT 100 * avg((label = 'POSITIVE')::INT) AS pos,
                   100 * avg((label = 'POSITIVE')::INT) FILTER (WHERE {cur.replace('mx.t', 't')}) AS pos_cur,
                   100 * avg((label = 'POSITIVE')::INT) FILTER (WHERE {prev.replace('mx.t', 't')}) AS pos_prev FROM j
            """
        ).iloc[0]
        row.update({"pos": s["pos"], "pos_cur": s["pos_cur"], "pos_prev": s["pos_prev"], "pos_source": "model-scored sample"})
    return row


@st.cache_data(ttl=_ttl, show_spinner=False)
def monthly_volume() -> pd.DataFrame:
    """Reviews per month per category since 2012, complete months only."""
    con = transform.connect()
    try:
        end = features.data_end(con).date()
    finally:
        con.close()
    return q("SELECT date_trunc('month', week)::DATE AS month, category, sum(review_count) AS reviews "
             "FROM category_weekly WHERE week >= DATE '2012-01-01' AND week < date_trunc('month', ?::DATE) "
             "GROUP BY 1, 2 ORDER BY 1", [end])


@st.cache_data(ttl=_ttl, show_spinner=False)
def category_split() -> pd.DataFrame:
    """Products and reviews per category."""
    return q("SELECT category, count(*) AS products, sum(review_count) AS reviews FROM products GROUP BY 1 ORDER BY 3 DESC")


@st.cache_data(ttl=_ttl, show_spinner=False)
def top_rated(n: int = 6) -> pd.DataFrame:
    """Best-rated products among those with plenty of reviews."""
    for min_reviews in (100, 30, 5):
        df = q(f"SELECT {SELECT_COLS} FROM {products_sql()} p WHERE p.review_count >= {min_reviews} "
               f"ORDER BY p.average_rating DESC, p.review_count DESC LIMIT {n}")
        if len(df) >= n:
            break
    return df


# ------------------------------------------------------------------ explorer
@st.cache_data(ttl=_ttl, show_spinner=False)
def facets() -> dict:
    """Filter options: categories, popular brands, price range."""
    cats = q("SELECT DISTINCT category FROM products ORDER BY 1")["category"].tolist()
    brands = q("SELECT brand FROM products WHERE brand IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 400")["brand"].tolist()
    pr = q("SELECT floor(min(price)) AS lo, ceil(quantile_cont(price, 0.99)) AS hi FROM products WHERE price IS NOT NULL").iloc[0]
    return {"categories": cats, "brands": brands, "price_lo": float(pr["lo"]), "price_hi": float(pr["hi"])}


@st.cache_data(ttl=_ttl, show_spinner=False)
def search_products(text: str, cats: tuple, brands: tuple, price: tuple, price_full: tuple, include_no_price: bool,
                    min_rating: float, sentiment: str, sort: str, page: int) -> tuple[pd.DataFrame, int]:
    """One page of matching products and the total match count."""
    conds, params = [], []
    for w in text.lower().split()[:6]:
        conds.append("(lower(p.title) LIKE ? OR lower(coalesce(p.brand, '')) LIKE ?)")
        params += [f"%{w}%", f"%{w}%"]
    if cats:
        conds.append(f"p.category IN ({','.join('?' * len(cats))})")
        params += list(cats)
    if brands:
        conds.append(f"p.brand IN ({','.join('?' * len(brands))})")
        params += list(brands)
    if tuple(price) != tuple(price_full) or not include_no_price:
        cond = "p.price BETWEEN ? AND ?"
        conds.append(f"({cond} OR p.price IS NULL)" if include_no_price else cond)
        params += [price[0], price[1]]
    if min_rating > 0:
        conds.append("p.average_rating >= ?")
        params.append(min_rating)
    if SENTIMENTS.get(sentiment):
        conds.append(SENTIMENTS[sentiment])
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    src = products_sql()
    total = int(q(f"SELECT count(*) AS n FROM {src} p {where}", params)["n"][0])
    df = q(f"SELECT {SELECT_COLS} FROM {src} p {where} ORDER BY {SORTS[sort]}, p.parent_asin LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}", params)
    return df, total


@st.cache_data(ttl=_ttl, show_spinner=False)
def products_by_asin(asins: tuple) -> pd.DataFrame:
    """Card data for specific ASINs (order preserved)."""
    if not asins:
        return pd.DataFrame()
    df = q(f"SELECT {SELECT_COLS} FROM {products_sql()} p WHERE p.parent_asin IN ({','.join('?' * len(asins))})", list(asins))
    return df.set_index("parent_asin").loc[[a for a in asins if a in set(df["parent_asin"])]].reset_index()


# ------------------------------------------------------------------ detail
@st.cache_data(ttl=_ttl, show_spinner=False)
def product(asin: str) -> dict | None:
    """Full product record (or None)."""
    df = q(f"SELECT p.*, p.pct_positive AS pct_pos FROM {products_sql()} p WHERE p.parent_asin = ?", [asin])
    return None if df.empty else df.iloc[0].to_dict()


@st.cache_data(ttl=_ttl, show_spinner=False)
def rating_counts(asin: str) -> dict[int, int]:
    """Review count per star."""
    df = q("SELECT round(rating)::INT AS star, count(*) AS n FROM reviews WHERE parent_asin = ? GROUP BY 1", [asin])
    return dict(zip(df["star"], df["n"]))


@st.cache_data(ttl=_ttl, show_spinner=False)
def helpful_reviews(asin: str, n: int = 5) -> pd.DataFrame:
    """Most helpful reviews of a product."""
    return q("SELECT rating, title, text, helpful_vote, verified_purchase, timestamp FROM reviews WHERE parent_asin = ? "
             "ORDER BY helpful_vote DESC, length(text) DESC LIMIT ?", [asin, n])


@st.cache_data(ttl=_ttl, show_spinner=False)
def product_options(text: str, limit: int = 30) -> pd.DataFrame:
    """Quick product search for pickers."""
    return search_products(text, (), (), (0.0, 0.0), (0.0, 0.0), True, 0.0, "Any", "Most reviewed", 1)[0].head(limit)


# ------------------------------------------------------------------ sentiment / forecast (wrappers)
@st.cache_data(ttl=_ttl, show_spinner="Scoring needs the pipeline first...")
def sentiment_tables() -> dict:
    """Confusion matrix, agreement, mean score by star, from the cached scores."""
    from src import sentiment

    scores = sentiment.score_reviews()
    return {
        "confusion": sentiment.confusion_matrix(scores),
        "agreement": sentiment.agreement(scores),
        "by_star": scores.groupby(scores["rating"].round().astype(int))["score"].mean().rename("avg_sentiment").reset_index(),
        "n": len(scores),
    }


@st.cache_data(ttl=_ttl, show_spinner=False)
def aspects(category: str | None) -> pd.DataFrame:
    """Keyword-based aspect sentiment."""
    from src import sentiment

    return sentiment.aspect_breakdown(category)


@st.cache_data(ttl=_ttl, show_spinner=False)
def sentiment_extremes(kind: str, n: int = 8) -> pd.DataFrame:
    """Most loved ('loved') or most criticised ('criticized') products with enough evidence."""
    order = "DESC" if kind == "loved" else "ASC"
    for min_scored, min_reviews, source in ((5, 50, "model"), (3, 30, "model"), (0, 100, None)):
        cond = f"p.sent_source = '{source}' AND " if source else ""
        df = q(f"SELECT {SELECT_COLS} FROM {products_sql()} p WHERE {cond} p.review_count >= {min_reviews} "
               f"AND p.pct_positive IS NOT NULL ORDER BY p.sentiment_score {order}, p.review_count DESC LIMIT {n}")
        if len(df) >= n:
            return df
    return df


@st.cache_resource(show_spinner="Loading forecasting model...")
def forecast_ready() -> bool:
    """Make sure the forecast model exists (trains once if needed)."""
    from src import forecast

    forecast.train()
    return True


@st.cache_data(ttl=_ttl, show_spinner=False)
def forecast_for(target: str, weeks: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(history, forecast) for a category or ASIN."""
    from src import forecast

    forecast_ready()
    return forecast.history(target), forecast.forecast(target, weeks)


@st.cache_data(ttl=_ttl, show_spinner=False)
def model_table() -> tuple[pd.DataFrame, dict]:
    """Model comparison table and raw results."""
    from src import forecast

    res = forecast.train()
    return pd.DataFrame(res["metrics"]).round(3), res
