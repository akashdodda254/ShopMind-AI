"""Forecast function and feature tests on the tiny synthetic dataset."""

import numpy as np
import pandas as pd
import pytest

from src import features, forecast

from .conftest import CAT


def test_make_features_uses_only_the_past() -> None:
    weeks = pd.date_range("2020-01-06", periods=30, freq="W-MON")
    df = pd.DataFrame({"week": weeks, "y": np.arange(30) % 7, "rating": 4.0})
    out = features.make_features(df)
    # lag_k at row i is the log-count k weeks earlier
    assert out["lag_1"].iloc[10] == pytest.approx(np.log1p(df["y"].iloc[9]))
    assert out["lag_4"].iloc[10] == pytest.approx(np.log1p(df["y"].iloc[6]))
    # a rolling feature never sees the current week: changing today's y must not change today's features
    changed = df.copy()
    changed.loc[20, "y"] = 999
    out2 = features.make_features(changed)
    cols = ["lag_1", "roll_mean_4", "roll_std_8", "roll_mean_13"]
    assert out.loc[20, cols].tolist() == out2.loc[20, cols].tolist()
    assert out["holiday_season"].eq(out["week"].dt.month.isin([11, 12]).astype(int)).all()


def test_train_and_forecast(tiny_env) -> None:
    forecast._bundle.cache_clear()
    result = forecast.train(force=True)
    assert set(result["best_model"]) == {"category", "products"}
    assert set(result["best_model"].values()) <= {"Ridge", "RandomForest", "HistGradientBoosting"}
    models = {r["model"] for r in result["metrics"]}
    assert {"Naive (last week)", "Ridge", "RandomForest", "HistGradientBoosting"} <= models

    fc = forecast.forecast(CAT, weeks=8)
    assert list(fc.columns) == ["week", "yhat", "lower", "upper"]
    assert len(fc) == 8
    assert fc["week"].is_monotonic_increasing and fc["week"].diff().dropna().eq(pd.Timedelta(weeks=1)).all()
    assert (fc["yhat"] >= 0).all()
    assert ((fc["lower"] <= fc["yhat"] + 1e-9) & (fc["yhat"] <= fc["upper"] + 1e-9)).all()
    assert (fc["upper"] - fc["lower"]).iloc[-1] >= (fc["upper"] - fc["lower"]).iloc[0]  # uncertainty grows with horizon


def test_forecast_product_and_errors(tiny_env) -> None:
    fc = forecast.forecast("P1", weeks=4)
    assert len(fc) == 4
    with pytest.raises(ValueError):
        forecast.forecast("DOES_NOT_EXIST")
