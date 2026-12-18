import numpy as np
import pandas as pd
import pytest

from tests.conftest import make_candles
from tradebot.backtest import CostModel, RiskRules, run_backtest
from tradebot.strategies import Action, BarContext, create_strategy
from tradebot.strategies.indicators import rsi


def ctx(history, in_position=False):
    return BarContext(history.index[-1] + pd.Timedelta(days=1), float(history["close"].iloc[-1]), history, in_position)


def closes_to_candles(closes):
    return make_candles([(c, c, c, c) for c in closes])


def test_rsi_extremes():
    assert rsi(pd.Series(np.arange(1, 30, dtype=float))) == 100.0
    assert rsi(pd.Series(np.arange(30, 1, -1, dtype=float))) == pytest.approx(0.0)
    assert np.isnan(rsi(pd.Series([1.0, 2.0])))


def test_rsi_known_value():
    # 번갈아 +1, -1 이면 평균 이익 = 평균 손실 근처 → RSI ≈ 50
    s = pd.Series([10 + (i % 2) for i in range(60)], dtype=float)
    assert rsi(s) == pytest.approx(50, abs=3)


def test_rsi_strategy_signals():
    s = create_strategy("rsi")
    down = closes_to_candles(np.linspace(100, 60, 30))
    up = closes_to_candles(np.linspace(60, 100, 30))
    assert s.on_bar(ctx(down))[0].action is Action.BUY
    assert s.on_bar(ctx(up, in_position=True))[0].action is Action.SELL
    assert s.on_bar(ctx(up)) == []


def test_ma_cross_signals():
    s = create_strategy("ma_cross", {"short": 3, "long": 5})
    assert s.warmup == 5
    up = closes_to_candles([10, 10, 10, 11, 12, 13])
    down = closes_to_candles([13, 13, 13, 12, 11, 10])
    assert s.on_bar(ctx(up))[0].action is Action.BUY
    assert s.on_bar(ctx(down, in_position=True))[0].action is Action.SELL
    assert s.on_bar(ctx(down)) == []
    with pytest.raises(ValueError):
        create_strategy("ma_cross", {"short": 60, "long": 20})


@pytest.mark.parametrize("name", ["volatility_breakout", "ma_cross", "rsi"])
def test_trend_filter_blocks_buys_in_downtrend(name):
    s = create_strategy(name, {"trend_ma": 5})
    assert s.warmup >= 5
    # 직전 종가 < 최근 5개 평균 → 매수 금지
    down = make_candles([(c + 1, c + 2, c - 2, c) for c in np.linspace(100, 60, 70)])
    assert all(sig.action is not Action.BUY for sig in s.on_bar(ctx(down)))


def test_trend_filter_allows_sell():
    s = create_strategy("rsi", {"trend_ma": 5, "sell_above": 50.0})
    hist = closes_to_candles(list(np.linspace(60, 100, 25)) + [99, 98])
    assert s.on_bar(ctx(hist, in_position=True))[0].action is Action.SELL


@pytest.mark.parametrize("name", ["ma_cross", "rsi"])
def test_new_strategies_backtest(random_candles, name):
    res = run_backtest(random_candles, create_strategy(name), 1_000_000, CostModel(), RiskRules(stop_loss_pct=10))
    assert len(res.trades) > 0
    assert all(t.exit_time >= t.entry_time for t in res.trades)


from dataclasses import replace as _replace

from tradebot.strategies.indicators import rsi_series

ALL = [("volatility_breakout", {"ma_period": 5}), ("ma_cross", {}), ("rsi", {}),
       ("ma_cross", {"trend_ma": 30}), ("rsi", {"trend_ma": 30, "buy_below": 45.0, "sell_above": 55.0})]


@pytest.mark.parametrize("name,params", ALL)
def test_no_lookahead_all_strategies(random_candles, name, params):
    """미래 캔들을 바꿔도 그 이전 거래는 똑같아야 한다 (미리 계산한 지표 포함)."""
    cut = 500
    base = run_backtest(random_candles, create_strategy(name, params), 1_000_000)
    altered = random_candles.copy()
    altered.iloc[cut:, :4] *= 1.7
    other = run_backtest(altered, create_strategy(name, params), 1_000_000)
    before = lambda r: [(t.entry_time, t.entry_price, t.exit_price) for t in r.trades
                        if t.exit_time < random_candles.index[cut]]
    assert before(base) == before(other)
    upto = lambda r: r.equity[r.equity.index < random_candles.index[cut]]
    assert upto(base).equals(upto(other))


@pytest.mark.parametrize("name,params", ALL)
def test_prepared_matches_live_path(random_candles, name, params):
    """백테스트(미리 계산)와 실시간 경로(매번 계산)가 같은 신호를 낸다."""
    fast = create_strategy(name, params)
    fast.prepare(random_candles)
    slow = create_strategy(name, params)
    for i in range(400, 460):
        ctx = BarContext(random_candles.index[i], float(random_candles["open"].iloc[i]),
                         random_candles.iloc[:i], in_position=bool(i % 2), bars_held=1)
        assert fast.on_bar(_replace(ctx, i=i)) == slow.on_bar(ctx)


def test_rsi_series_matches_scalar(random_candles):
    closes = random_candles["close"].iloc[:400]
    assert rsi_series(closes).iloc[-1] == pytest.approx(rsi(closes), abs=1e-6)
