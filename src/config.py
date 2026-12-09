"""Project paths and settings."""

from pathlib import Path

from dotenv import load_dotenv

ROOT: Path = Path(__file__).resolve().parents[1]
ENV_FILE: Path = ROOT / ".env"

DATA_DIR: Path = ROOT / "data"
RAW_DIR: Path = DATA_DIR / "raw"
PROCESSED_DIR: Path = DATA_DIR / "processed"
CACHE_DIR: Path = DATA_DIR / "cache"

# --- Data -----------------------------------------------------------------
CATEGORIES: list[str] = ["All_Beauty", "Amazon_Fashion"]
BASE_URL: str = "https://datarepo.eng.ucsd.edu/mcauley_group/data/amazon_2023/raw"
MIN_REVIEWS: int = 5  # keep products with at least this many reviews (and an image)

# Processed tables (Parquet) and the DuckDB file holding views over them.
PRODUCTS_PQ: Path = PROCESSED_DIR / "products.parquet"
REVIEWS_PQ: Path = PROCESSED_DIR / "reviews.parquet"
PRODUCT_WEEKLY_PQ: Path = PROCESSED_DIR / "product_weekly.parquet"
CATEGORY_WEEKLY_PQ: Path = PROCESSED_DIR / "category_weekly.parquet"
FEATURES_PQ: Path = PROCESSED_DIR / "features.parquet"
DB_FILE: Path = PROCESSED_DIR / "shopmind.duckdb"

# --- Forecasting ----------------------------------------------------------
FORECAST_START: str = "2018-01-01"  # weekly series start here (older data is sparse)
TOP_PRODUCTS: int = 200  # products with their own forecast model series
FORECAST_MODEL: Path = CACHE_DIR / "forecast_model.joblib"
FORECAST_METRICS: Path = CACHE_DIR / "forecast_metrics.json"

# --- Sentiment ------------------------------------------------------------
SENTIMENT_MODEL: str = "distilbert-base-uncased-finetuned-sst-2-english"
SENTIMENT_SAMPLE: int = 30_000
SENTIMENT_SCORES_PQ: Path = CACHE_DIR / "sentiment_scores.parquet"
SENTIMENT_PRODUCT_PQ: Path = CACHE_DIR / "sentiment_product.parquet"
SUMMARY_DIR: Path = CACHE_DIR / "summaries"

# --- RAG ------------------------------------------------------------------
EMBED_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
RAG_TOP_PRODUCTS: int = 2_000
RAG_MAX_REVIEWS_PER_PRODUCT: int = 30
FAISS_INDEX: Path = CACHE_DIR / "reviews.faiss"
RAG_META_PQ: Path = CACHE_DIR / "reviews_meta.parquet"

load_dotenv(ENV_FILE)


def ensure_dirs() -> None:
    """Create the data folders if they are missing."""
    for path in (RAW_DIR, PROCESSED_DIR, CACHE_DIR, SUMMARY_DIR):
        path.mkdir(parents=True, exist_ok=True)
