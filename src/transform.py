"""Turn raw jsonl.gz files into clean Parquet tables with DuckDB (streamed, never loaded into pandas)."""

import sys
from pathlib import Path

import duckdb

from src import config, ingest

REVIEW_COLS = (
    "{'parent_asin':'VARCHAR','user_id':'VARCHAR','rating':'DOUBLE','title':'VARCHAR',"
    "'text':'VARCHAR','helpful_vote':'BIGINT','verified_purchase':'BOOLEAN','timestamp':'BIGINT'}"
)
META_COLS = (
    "{'parent_asin':'VARCHAR','title':'VARCHAR','main_category':'VARCHAR','store':'VARCHAR',"
    "'price':'VARCHAR','average_rating':'DOUBLE','rating_number':'BIGINT',"
    "'description':'VARCHAR[]','features':'VARCHAR[]','categories':'VARCHAR[]',"
    "'images':'STRUCT(hi_res VARCHAR, large VARCHAR, thumb VARCHAR, variant VARCHAR)[]'}"
)


def _views() -> dict[str, Path]:
    """Core tables: view name -> Parquet file (read from config at call time)."""
    return {
        "products": config.PRODUCTS_PQ,
        "reviews": config.REVIEWS_PQ,
        "product_weekly": config.PRODUCT_WEEKLY_PQ,
        "category_weekly": config.CATEGORY_WEEKLY_PQ,
    }


def _optional_views() -> dict[str, Path]:
    """Tables created by later steps; exposed as views only once their file exists."""
    return {"product_sentiment": config.SENTIMENT_PRODUCT_PQ}


def _sql_path(path: Path) -> str:
    """Path as a DuckDB string literal body (forward slashes)."""
    return path.as_posix().replace("'", "''")


def _json_union(kind: str, cols: str, categories: list[str]) -> str:
    """SQL that reads every category file of one kind and tags rows with their category."""
    parts = []
    for cat in categories:
        raw = ingest.find_raw(cat if kind == "reviews" else f"meta_{cat}")
        if raw is None:
            raise FileNotFoundError(f"Raw file for {kind}/{cat} not found in {config.RAW_DIR}. Run: python -m src.ingest")
        path = _sql_path(raw)
        parts.append(
            f"SELECT *, '{cat}' AS category FROM read_json('{path}', format='newline_delimited', "
            f"columns={cols}, maximum_object_size=33554432, ignore_errors=true)"
        )
    return " UNION ALL ".join(parts)


def _con() -> duckdb.DuckDBPyConnection:
    """In-memory connection tuned for an 8 GB machine."""
    con = duckdb.connect()
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    con.execute("SET memory_limit='4GB'")
    con.execute(f"SET temp_directory='{_sql_path(config.CACHE_DIR / 'duckdb_tmp')}'")
    con.execute("SET preserve_insertion_order=false")
    con.execute("SET enable_progress_bar=false")
    return con


def build_tables(categories: list[str] | None = None, force: bool = False) -> None:
    """Build products, reviews, product_weekly and category_weekly Parquet files."""
    categories = categories or config.CATEGORIES
    if not force and all(p.exists() for p in _views().values()):
        print("Tables already built (use --force to rebuild).")
        create_views()
        return
    config.ensure_dirs()
    con = _con()

    print("1/4 counting reviews per product ...")
    con.execute(
        "CREATE TEMP TABLE counts AS SELECT parent_asin, count(*) AS n FROM ("
        + _json_union("reviews", "{'parent_asin':'VARCHAR'}", categories)
        + ") WHERE parent_asin IS NOT NULL GROUP BY 1"
    )

    print("2/4 building products (needs an image and enough reviews) ...")
    con.execute(
        f"""
        COPY (
          WITH meta AS (
            SELECT *, list_filter(
                list_transform(images, lambda x: coalesce(nullif(x.hi_res, ''), nullif(x.large, ''))),
                lambda u: u IS NOT NULL) AS urls
            FROM ({_json_union("meta", META_COLS, categories)})
            WHERE parent_asin IS NOT NULL AND title IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY parent_asin) = 1
          )
          SELECT m.parent_asin,
                 trim(m.title) AS title,
                 m.category,
                 m.main_category,
                 nullif(trim(m.store), '') AS brand,
                 try_cast(m.price AS DOUBLE) AS price,
                 m.average_rating,
                 m.rating_number,
                 array_to_string(m.description, ' ') AS description,
                 m.features,
                 m.categories,
                 m.urls[1] AS main_image_url,
                 m.urls AS all_image_urls,
                 c.n AS review_count
          FROM meta m JOIN counts c USING (parent_asin)
          WHERE len(m.urls) >= 1 AND c.n >= {config.MIN_REVIEWS}
        ) TO '{_sql_path(config.PRODUCTS_PQ)}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    con.execute(f"CREATE TEMP VIEW products AS SELECT * FROM read_parquet('{_sql_path(config.PRODUCTS_PQ)}')")

    print("3/4 building reviews for kept products ...")
    con.execute(
        f"""
        COPY (
          SELECT (hash(r.parent_asin || '|' || coalesce(r.user_id, '') || '|' || r.timestamp::VARCHAR)
                  % 9007199254740991)::BIGINT AS review_id,
                 r.parent_asin, r.user_id, r.rating, r.title, r.text,
                 coalesce(r.helpful_vote, 0) AS helpful_vote,
                 coalesce(r.verified_purchase, false) AS verified_purchase,
                 epoch_ms(r.timestamp) AS timestamp
          FROM ({_json_union("reviews", REVIEW_COLS, categories)}) r
          WHERE r.parent_asin IN (SELECT parent_asin FROM products)
            AND r.rating IS NOT NULL AND r.timestamp IS NOT NULL
        ) TO '{_sql_path(config.REVIEWS_PQ)}' (FORMAT parquet, COMPRESSION zstd)
        """
    )

    print("4/4 building weekly aggregates ...")
    reviews = f"read_parquet('{_sql_path(config.REVIEWS_PQ)}')"
    con.execute(
        f"""
        COPY (
          SELECT parent_asin, date_trunc('week', timestamp)::DATE AS week,
                 count(*) AS review_count, avg(rating) AS avg_rating
          FROM {reviews} GROUP BY 1, 2 ORDER BY 1, 2
        ) TO '{_sql_path(config.PRODUCT_WEEKLY_PQ)}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    con.execute(
        f"""
        COPY (
          SELECT p.category, date_trunc('week', r.timestamp)::DATE AS week,
                 count(*) AS review_count, avg(r.rating) AS avg_rating
          FROM {reviews} r JOIN products p USING (parent_asin) GROUP BY 1, 2 ORDER BY 1, 2
        ) TO '{_sql_path(config.CATEGORY_WEEKLY_PQ)}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    con.close()
    create_views()
    print_counts()


def create_views() -> None:
    """(Re)create data/processed/shopmind.duckdb with one view per Parquet table."""
    con = duckdb.connect(str(config.DB_FILE))
    for name, path in {**_views(), **{k: v for k, v in _optional_views().items() if v.exists()}}.items():
        con.execute(f"CREATE OR REPLACE VIEW {name} AS SELECT * FROM read_parquet('{_sql_path(path)}')")
    con.close()


def connect(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    """Open the project database (views over Parquet). Read-only by default."""
    if not config.DB_FILE.exists():
        create_views()
    return duckdb.connect(str(config.DB_FILE), read_only=read_only)


def print_counts() -> None:
    """Print the row count of every table."""
    con = connect()
    print("\nRow counts")
    for name in _views():
        n = con.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        print(f"  {name:<16}{n:>12,}")
    con.close()


if __name__ == "__main__":
    build_tables(force="--force" in sys.argv)
