"""Shared fixtures: put the repo on sys.path and build a tiny synthetic dataset in a temp folder."""

import gzip
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import config  # noqa: E402

CAT = "Test_Cat"


def _write_raw(raw_dir: Path) -> None:
    """Create synthetic meta + review files (one gzip, one plain, to exercise both formats)."""
    rnd = random.Random(0)
    img = lambda: [{"thumb": "t.jpg", "large": "large.jpg", "hi_res": "hires.jpg", "variant": "MAIN"}]  # noqa: E731
    meta = [
        # parent_asin, price, images
        ("P1", 19.99, img()), ("P2", "None", img()), ("P3", None, [{"large": "only_large.jpg", "variant": "MAIN"}]),
        ("NOIMG", 5.0, []), ("FEW", 7.0, img()),
    ]
    with open(raw_dir / f"meta_{CAT}.jsonl", "w") as fh:
        for asin, price, images in meta:
            fh.write(json.dumps({
                "parent_asin": asin, "title": f"Product {asin}", "main_category": "Beauty", "store": f"Brand {asin}",
                "price": price, "average_rating": 4.2, "rating_number": 100, "description": ["d1", "d2"],
                "features": ["f1"], "categories": ["Beauty"], "images": images, "details": {"x": 1},
            }) + "\n")
    start = datetime(2019, 1, 7, tzinfo=timezone.utc)
    with gzip.open(raw_dir / f"{CAT}.jsonl.gz", "wt") as fh:
        for asin, n in (("P1", 400), ("P2", 400), ("P3", 400), ("NOIMG", 20), ("FEW", 3)):
            for i in range(n):
                ts = start + timedelta(days=rnd.randint(0, 1700), hours=rnd.randint(0, 23))
                fh.write(json.dumps({
                    "parent_asin": asin, "user_id": f"u{i % 50}", "rating": float(rnd.choice([1, 2, 3, 4, 4, 5, 5, 5])),
                    "title": "t", "text": "some review text " * rnd.randint(1, 5), "helpful_vote": rnd.randint(0, 4),
                    "verified_purchase": rnd.random() > 0.3, "timestamp": int(ts.timestamp() * 1000),
                }) + "\n")


@pytest.fixture(scope="session")
def tiny_env(tmp_path_factory: pytest.TempPathFactory):
    """Point config at a temp data folder, build all tables from synthetic raw files, yield the folder."""
    base = tmp_path_factory.mktemp("data")
    (base / "raw").mkdir()
    _write_raw(base / "raw")
    mp = pytest.MonkeyPatch()
    paths = {
        "RAW_DIR": base / "raw", "PROCESSED_DIR": base / "processed", "CACHE_DIR": base / "cache",
        "PRODUCTS_PQ": base / "processed" / "products.parquet", "REVIEWS_PQ": base / "processed" / "reviews.parquet",
        "PRODUCT_WEEKLY_PQ": base / "processed" / "product_weekly.parquet",
        "CATEGORY_WEEKLY_PQ": base / "processed" / "category_weekly.parquet",
        "FEATURES_PQ": base / "processed" / "features.parquet", "DB_FILE": base / "processed" / "t.duckdb",
        "FORECAST_MODEL": base / "cache" / "fm.joblib", "FORECAST_METRICS": base / "cache" / "fm.json",
        "SENTIMENT_PRODUCT_PQ": base / "cache" / "sp.parquet", "SUMMARY_DIR": base / "cache" / "summaries",
        "CATEGORIES": [CAT],
    }
    for name, value in paths.items():
        mp.setattr(config, name, value)
    config.ensure_dirs()
    from src import transform

    transform.build_tables([CAT])
    yield base
    mp.undo()
