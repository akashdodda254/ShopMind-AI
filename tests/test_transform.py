"""Transform tests on the tiny synthetic dataset."""

import pandas as pd

from src import transform


def test_products_filtered_and_cleaned(tiny_env) -> None:
    con = transform.connect()
    products = con.execute("SELECT * FROM products ORDER BY parent_asin").df()
    con.close()
    assert products["parent_asin"].tolist() == ["P1", "P2", "P3"]  # NOIMG has no image, FEW has <5 reviews
    by = products.set_index("parent_asin")
    assert by.loc["P1", "price"] == 19.99
    assert pd.isna(by.loc["P2", "price"]) and pd.isna(by.loc["P3", "price"])  # 'None' string and null both -> NULL
    assert by.loc["P1", "main_image_url"] == "hires.jpg"  # hi_res preferred
    assert by.loc["P3", "main_image_url"] == "only_large.jpg"  # falls back to large
    assert by.loc["P1", "brand"] == "Brand P1"
    assert (products["review_count"] == 400).all()


def test_reviews_have_datetime_and_only_kept_products(tiny_env) -> None:
    con = transform.connect()
    reviews = con.execute("SELECT * FROM reviews").df()
    con.close()
    assert set(reviews["parent_asin"]) == {"P1", "P2", "P3"}
    assert pd.api.types.is_datetime64_any_dtype(reviews["timestamp"])
    assert reviews["review_id"].is_unique


def test_weekly_tables_add_up(tiny_env) -> None:
    con = transform.connect()
    n_reviews = con.execute("SELECT count(*) FROM reviews").fetchone()[0]
    pw = con.execute("SELECT sum(review_count) FROM product_weekly").fetchone()[0]
    cw = con.execute("SELECT sum(review_count) FROM category_weekly").fetchone()[0]
    mondays = con.execute("SELECT count(*) FROM product_weekly WHERE dayofweek(week) <> 1").fetchone()[0]
    con.close()
    assert pw == cw == n_reviews == 1200
    assert mondays == 0  # weeks start on Monday


def test_connection_is_read_only(tiny_env) -> None:
    import duckdb
    import pytest

    con = transform.connect()
    with pytest.raises(duckdb.Error):
        con.execute("CREATE TABLE x AS SELECT 1")
    con.close()
