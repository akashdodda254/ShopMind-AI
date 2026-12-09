"""Demand forecasting with scikit-learn.

Weekly review count is the demand proxy (no real sales numbers exist in this dataset).
One global model is trained on category-level and top-N product series (log1p scale),
using a time-based split. Forecasts are recursive (each predicted week feeds the next one);
intervals come from held-out residuals, widened with sqrt(horizon).
"""

import json
from functools import lru_cache

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from src import config, features, transform

TEST_WEEKS = 26
INTERVAL = 0.80  # prediction-interval coverage (80th percentile of absolute held-out residuals)


def _prep(df: pd.DataFrame) -> pd.DataFrame:
    """Model input: feature columns with missing early lags filled by 0 (= log1p of zero demand)."""
    return df[features.FEATURE_COLS].astype(float).fillna(0.0)


def _models() -> dict[str, object]:
    """The candidate models (the naive baseline is handled separately)."""
    return {
        "Ridge": make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "RandomForest": RandomForestRegressor(
            n_estimators=150, max_depth=12, min_samples_leaf=5, n_jobs=-1, random_state=42
        ),
        "HistGradientBoosting": HistGradientBoostingRegressor(
            max_iter=300, learning_rate=0.05, max_depth=6, random_state=42
        ),
    }


def _metrics(y: np.ndarray, pred: np.ndarray) -> dict[str, float]:
    """MAE, RMSE and MAPE (MAPE ignores weeks with zero actual demand)."""
    err = y - pred
    nz = y > 0
    return {
        "MAE": float(np.abs(err).mean()),
        "RMSE": float(np.sqrt((err**2).mean())),
        "MAPE_%": float((np.abs(err[nz]) / y[nz]).mean() * 100) if nz.any() else float("nan"),
    }


def train(force: bool = False) -> dict:
    """Train/evaluate models per segment (category, products), save the best of each with joblib."""
    if config.FORECAST_MODEL.exists() and config.FORECAST_METRICS.exists() and not force:
        return json.loads(config.FORECAST_METRICS.read_text())

    feats = features.build()
    feats = feats[feats["age_weeks"] >= 8].reset_index(drop=True)  # need a little history
    cutoff = feats["week"].max() - pd.Timedelta(weeks=TEST_WEEKS)
    rows: list[dict] = []
    bundle: dict[str, dict] = {}
    result: dict = {"test_weeks": TEST_WEEKS, "cutoff": str(cutoff.date()), "best_model": {}, "mae_improvement_vs_naive_%": {}}

    for segment, flag in (("category", 1), ("products", 0)):  # separate models: the two kinds of series differ a lot
        seg = feats[feats["is_category"] == flag]
        train_df, test_df = seg[seg["week"] <= cutoff], seg[seg["week"] > cutoff]  # time split, no shuffling
        X_tr, y_tr, X_te = _prep(train_df), train_df["y_rel"], _prep(test_df)
        y_raw, y_log, base = test_df["y"].to_numpy(), test_df["y_log"].to_numpy(), test_df["level"].to_numpy()

        preds = {"Naive (last week)": test_df["lag_1"].fillna(0).to_numpy()}
        for name, model in _models().items():
            print(f"[{segment}] training {name} ...")
            model.fit(X_tr, y_tr)
            preds[name] = base + model.predict(X_te)  # models predict the change from the recent level
        for name, p_log in preds.items():
            rows.append({"model": name, "segment": segment, "log_RMSE": float(np.sqrt(((y_log - p_log) ** 2).mean())),
                         **_metrics(y_raw, np.clip(np.expm1(p_log), 0, None))})

        seg_rows = [r for r in rows if r["segment"] == segment]
        best = min((r for r in seg_rows if not r["model"].startswith("Naive")), key=lambda r: r["log_RMSE"])["model"]
        naive = next(r for r in seg_rows if r["model"].startswith("Naive"))
        best_row = next(r for r in seg_rows if r["model"] == best)
        resid = np.abs(y_log - preds[best])
        final = _models()[best].fit(_prep(seg), seg["y_rel"])  # refit on all data for live forecasts
        bundle[segment] = {"model": final, "name": best, "interval_q": float(np.quantile(resid, INTERVAL))}
        result["best_model"][segment] = best
        result["mae_improvement_vs_naive_%"][segment] = round(100 * (1 - best_row["MAE"] / naive["MAE"]), 1)
        result[f"{segment}_mape_%"] = round(best_row["MAPE_%"], 1)
        result[f"{segment}_naive_mape_%"] = round(naive["MAPE_%"], 1)

    joblib.dump(bundle, config.FORECAST_MODEL)
    result["metrics"] = rows
    config.FORECAST_METRICS.write_text(json.dumps(result, indent=2))
    print_table(result)
    return result


def print_table(result: dict) -> None:
    """Print the model comparison table."""
    df = pd.DataFrame(result["metrics"]).round(3)
    print(f"\nOne-step-ahead test metrics (last {result['test_weeks']} weeks, after {result['cutoff']})")
    print(df.to_string(index=False))
    print(f"\nBest model per segment: {result['best_model']}")
    print(f"MAE improvement vs naive baseline (%, negative = worse): {result['mae_improvement_vs_naive_%']}")


def metrics_table() -> pd.DataFrame:
    """Model comparison as a DataFrame (trains first if needed)."""
    return pd.DataFrame(train()["metrics"]).round(3)


@lru_cache(maxsize=1)
def _bundle() -> dict:
    """Load the saved model, training it first if it does not exist yet."""
    if not config.FORECAST_MODEL.exists():
        train()
    return joblib.load(config.FORECAST_MODEL)


def resolve_series_id(asin_or_category: str) -> str:
    """Accept 'All_Beauty', 'cat:All_Beauty', 'asin:B0..' or a bare ASIN."""
    key = asin_or_category.strip()
    if ":" in key:
        return key
    return f"cat:{key}" if key in config.CATEGORIES else f"asin:{key}"


def history(asin_or_category: str) -> pd.DataFrame:
    """Weekly history (week, y, rating) for one category or product, zero-filled."""
    sid = resolve_series_id(asin_or_category)
    kind, key = sid.split(":", 1)
    con = transform.connect()
    last_week = pd.Timestamp(con.execute("SELECT max(week) FROM category_weekly").fetchone()[0]) - pd.Timedelta(weeks=1)
    if kind == "cat":
        sql = "SELECT week, review_count, avg_rating FROM category_weekly WHERE category = ?"
    else:
        sql = "SELECT week, review_count, avg_rating FROM product_weekly WHERE parent_asin = ?"
    weekly = con.execute(sql, [key]).df()
    con.close()
    if weekly.empty:
        raise ValueError(f"No weekly data for {asin_or_category!r}")
    weekly["week"] = pd.to_datetime(weekly["week"])
    return features._complete_weeks(weekly, last_week)


def forecast(asin_or_category: str, weeks: int = 8) -> pd.DataFrame:
    """Forecast weekly review count (demand proxy). Returns columns: week, yhat, lower, upper."""
    sid = resolve_series_id(asin_or_category)
    is_cat = sid.startswith("cat:")
    seg = _bundle()["category" if is_cat else "products"]
    model, half_width = seg["model"], seg["interval_q"]
    df = history(asin_or_category)
    out = []
    for h in range(1, weeks + 1):
        nxt = df["week"].iloc[-1] + pd.Timedelta(weeks=1)
        df = pd.concat(
            [df, pd.DataFrame({"week": [nxt], "y": [0.0], "rating": [df["rating"].iloc[-1]]})], ignore_index=True
        )
        row = features.make_features(df).tail(1).assign(is_category=int(is_cat))
        p_log = float(row["level"].iloc[0] + model.predict(_prep(row))[0])
        df.loc[df.index[-1], "y"] = max(np.expm1(p_log), 0.0)  # feed the prediction back in
        scale = np.sqrt(h)
        out.append(
            {
                "week": nxt,
                "yhat": max(np.expm1(p_log), 0.0),
                "lower": max(np.expm1(p_log - half_width * scale), 0.0),
                "upper": max(np.expm1(p_log + half_width * scale), 0.0),
            }
        )
    return pd.DataFrame(out)


if __name__ == "__main__":
    import sys

    train(force="--force" in sys.argv)
    for c in config.CATEGORIES:
        try:
            print(f"\n{c}\n", forecast(c).assign(week=lambda d: d["week"].dt.date).round(1).to_string(index=False))
        except ValueError as e:
            print(e)
