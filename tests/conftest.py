import numpy as np
import pandas as pd
import pytest


def make_candles(rows, start="2024-01-01", freq="D"):
    """rows: [(open, high, low, close), ...]"""
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz="UTC", name="time")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx, dtype=float)
    df["volume"] = 1.0
    df["value"] = df["close"]
    return df


@pytest.fixture
def random_candles():
    rng = np.random.default_rng(0)
    n = 800
    close = 50_000_000 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, n)))
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.002, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.015, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.015, n)))
    return make_candles(list(zip(open_, high, low, close)))
