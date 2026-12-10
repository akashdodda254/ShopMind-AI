"""Weekly time-series features for demand forecasting.

Demand proxy: weekly review count (there are no real sales numbers in this dataset).
Counts are modelled on a log1p scale so category series (thousands/week) and product
series (0-5/week) can share one model. Every feature for week t only uses weeks < t.
"""

import numpy as np
import pandas as pd

from src import config, transform

LAGS = (1, 2, 4, 8)
# Model inputs are expressed relative to the recent level (roll_mean_4, in log space) so that
# tiny product series and huge category series look alike; `level` keeps the scale information.
FEATURE_COLS = [
    "level",
    *(f"lag_{k}_rel" for k in LAGS),
    "roll_std_4", "roll_std_8", "roll_mean_8_rel", "roll_mean_13_rel",
    "week_of_year", "month", "holiday_season", "age_weeks",
    "rating_trend", "is_category",
]


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add features to ONE weekly series.

    `df` needs sorted, consecutive weeks with columns: week (datetime), y (review count), rating (avg stars).
    Returns df with `y_log`, `y_rel` (target: y_log minus the recent level) and every FEATURE_COLS column
    except is_category. Absolute lags (lag_1...) and rolling means are kept too.
    """
    out = df.copy()
    out["y_log"] = np.log1p(out["y"].astype(float))
    past = out["y_log"].shift(1)  # only information available before week t
    for k in LAGS:
        out[f"lag_{k}"] = out["y_log"].shift(k)
    for w in (4, 8):
        out[f"roll_mean_{w}"] = past.rolling(w, min_periods=1).mean()
        out[f"roll_std_{w}"] = past.rolling(w, min_periods=2).std().fillna(0.0)
    out["roll_mean_13"] = past.rolling(13, min_periods=1).mean()
    out["level"] = out["roll_mean_4"]
    for k in LAGS:
        out[f"lag_{k}_rel"] = out[f"lag_{k}"] - out["level"]
    out["roll_mean_8_rel"] = out["roll_mean_8"] - out["level"]
    out["roll_mean_13_rel"] = out["roll_mean_13"] - out["level"]
    out["y_rel"] = out["y_log"] - out["level"]
    iso = out["week"].dt.isocalendar()
    out["week_of_year"] = iso.week.astype(int)
    out["month"] = out["week"].dt.month
    out["holiday_season"] = out["week"].dt.month.isin([11, 12]).astype(int)  # Black Friday to Christmas
    out["age_weeks"] = np.arange(len(out))  # weeks since the series' first review
    rating = out["rating"].ffill().shift(1)
    out["rating_trend"] = (rating.rolling(4, min_periods=1).mean() - rating.rolling(13, min_periods=1).mean()).fillna(0.0)
    return out


def last_complete_week(totals: pd.Series, ratio: float = 0.6) -> pd.Timestamp:
    """Latest fully collected week.

    The dataset stops part-way through its final weeks, which would look like a demand crash.
    Walk back from the end while a week has less than `ratio` of the median of the 4 weeks before it.
    `totals` is indexed by week (all categories summed), sorted ascending.
    """
    end = len(totals) - 1
    while end >= 4 and totals.iloc[end] < ratio * totals.iloc[end - 4 : end].median():
        end -= 1
    return pd.Timestamp(totals.index[end])


def data_end(con) -> pd.Timestamp:
    """Last complete week in the database."""
    df = con.execute("SELECT week, sum(review_count) AS n FROM category_weekly GROUP BY 1 ORDER BY 1").df()
    return last_complete_week(df.set_index("week")["n"])


def _complete_weeks(weekly: pd.DataFrame, last_week: pd.Timestamp) -> pd.DataFrame:
    """Reindex one series to consecutive weeks (zero-fill), from its first week to `last_week`."""
    start = max(weekly["week"].min(), pd.Timestamp(config.FORECAST_START))
    idx = pd.date_range(start, last_week, freq="W-MON")
    full = weekly.set_index("week").reindex(idx)
    full["review_count"] = full["review_count"].fillna(0)
    full = full.rename(columns={"review_count": "y", "avg_rating": "rating"})
    full.index.name = "week"
    return full[["y", "rating"]].reset_index()


def load_series() -> dict[str, pd.DataFrame]:
    """Weekly series for every category and the top-N products, keyed 'cat:<name>' / 'asin:<id>'."""
    con = transform.connect()
    last_week = data_end(con)  # trailing partial weeks are dropped
    cat = con.execute(
        "SELECT category, week, review_count, avg_rating FROM category_weekly WHERE week >= ?",
        [config.FORECAST_START],
    ).df()
    prod = con.execute(
        f"""
        WITH top AS (
          SELECT parent_asin FROM product_weekly WHERE week >= ?
          GROUP BY 1 ORDER BY sum(review_count) DESC LIMIT {config.TOP_PRODUCTS}
        )
        SELECT parent_asin, week, review_count, avg_rating FROM product_weekly
        WHERE parent_asin IN (SELECT parent_asin FROM top) AND week >= ?
        """,
        [config.FORECAST_START, config.FORECAST_START],
    ).df()
    con.close()
    series: dict[str, pd.DataFrame] = {}
    for key, g in cat.groupby("category"):
        g = g.assign(week=pd.to_datetime(g["week"]))
        series[f"cat:{key}"] = _complete_weeks(g, last_week)
    for key, g in prod.groupby("parent_asin"):
        g = g.assign(week=pd.to_datetime(g["week"]))
        series[f"asin:{key}"] = _complete_weeks(g, last_week)
    return series


def build(force: bool = False) -> pd.DataFrame:
    """Build (or load the cached) feature table for every series."""
    if config.FEATURES_PQ.exists() and not force:
        return pd.read_parquet(config.FEATURES_PQ)
    frames = []
    for key, df in load_series().items():
        f = make_features(df)
        f.insert(0, "series_id", key)
        f["is_category"] = int(key.startswith("cat:"))
        frames.append(f)
    feats = pd.concat(frames, ignore_index=True)
    feats.to_parquet(config.FEATURES_PQ, index=False)
    print(f"features: {len(feats):,} rows, {feats['series_id'].nunique()} series -> {config.FEATURES_PQ.name}")
    return feats


if __name__ == "__main__":
    import sys

    build(force="--force" in sys.argv)
