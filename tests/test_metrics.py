import math

import pandas as pd
import pytest

from tradebot.backtest import BacktestResult, Criteria, Trade, compute_metrics, evaluate


def trade(cost, proceeds):
    t = pd.Timestamp("2024-01-01", tz="UTC")
    return Trade(t, 1.0, 1.0, cost, t, 1.0, proceeds, "x")


def test_metrics_known_values():
    idx = pd.date_range("2024-01-01", periods=5, freq="D", tz="UTC")
    equity = pd.Series([100, 120, 90, 110, 130.0], index=idx)
    trades = [trade(100, 110), trade(100, 95), trade(100, 120), trade(100, 90)]  # +10 -5 +20 -10 %
    res = BacktestResult(trades, equity, 100.0, pd.Series([10, 11, 12, 13, 15.0], index=idx))
    m = compute_metrics(res)
    assert m["total_return_pct"] == pytest.approx(30)
    assert m["mdd_pct"] == pytest.approx(25)  # 120 → 90
    assert m["win_rate_pct"] == pytest.approx(50)
    assert m["avg_win_pct"] == pytest.approx(15)
    assert m["avg_loss_pct"] == pytest.approx(7.5)
    assert m["expectancy_pct"] == pytest.approx(0.5 * 15 - 0.5 * 7.5)
    assert m["profit_factor"] == pytest.approx(30 / 15)
    assert m["buy_hold_return_pct"] == pytest.approx(50)

    checks = evaluate(m, Criteria())
    assert checks["기대값 > 0"] and checks["PF ≥ 1.3"]
    assert not checks["MDD ≤ 20%"] and not checks["거래 ≥ 30회"]


def test_no_losses_profit_factor_inf():
    idx = pd.date_range("2024-01-01", periods=2, freq="D", tz="UTC")
    res = BacktestResult([trade(100, 110)], pd.Series([100, 110.0], index=idx), 100.0, pd.Series([1, 1.0], index=idx))
    assert math.isinf(compute_metrics(res)["profit_factor"])


def test_mdd_counts_loss_from_initial_capital():
    idx = pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC")
    res = BacktestResult([], pd.Series([70, 80, 90.0], index=idx), 100.0, pd.Series([1, 1, 1.0], index=idx))
    assert compute_metrics(res)["mdd_pct"] == pytest.approx(30)
