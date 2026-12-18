import pandas as pd
import pytest

from tests.conftest import make_candles
from tradebot.strategies import Action, BarContext, create_strategy, registered_strategies


def ctx(history, open_, in_position=False, bars_held=0):
    return BarContext(pd.Timestamp("2024-02-01", tz="UTC"), open_, history, in_position, None, bars_held)


def test_registry():
    assert "volatility_breakout" in registered_strategies()
    with pytest.raises(ValueError):
        create_strategy("nope")
    with pytest.raises(ValueError):
        create_strategy("volatility_breakout", {"kk": 1})


def test_breakout_target():
    hist = make_candles([(100, 120, 90, 110)])  # 범위 30
    sigs = create_strategy("volatility_breakout", {"k": 0.5}).on_bar(ctx(hist, 112))
    assert len(sigs) == 1 and sigs[0].action is Action.BUY
    assert sigs[0].price == pytest.approx(112 + 15)


def test_time_exit_then_new_entry_same_bar():
    hist = make_candles([(100, 120, 90, 110)])
    sigs = create_strategy("volatility_breakout").on_bar(ctx(hist, 112, in_position=True, bars_held=1))
    assert [s.action for s in sigs] == [Action.SELL, Action.BUY]


def test_ma_filter_blocks_buy_in_downtrend():
    hist = make_candles([(100, 101, 99, 100)] * 5)
    s = create_strategy("volatility_breakout", {"ma_period": 5})
    assert s.warmup == 5
    assert s.on_bar(ctx(hist, 95)) == []
    assert s.on_bar(ctx(hist, 105))[0].action is Action.BUY
