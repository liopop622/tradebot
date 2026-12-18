import pytest

from tests.conftest import make_candles
from tradebot.backtest import CostModel, RiskRules, run_backtest
from tradebot.strategies import Action, Signal, Strategy, create_strategy

NO_COST = CostModel(fee_rate=0.0, slippage=0.0)


def vb(**p):
    return create_strategy("volatility_breakout", {"k": 0.5, **p})


def test_breakout_fill_with_fees_and_slippage():
    candles = make_candles([
        (100, 110, 90, 100),   # 범위 20
        (100, 115, 95, 112),   # 목표 110 돌파 → 110에 매수
        (120, 135, 118, 121),  # 시가 120에 매도, 목표 120+(115-95)*0.5=130 돌파 → 재매수
        (121, 122, 119, 120),  # 시가 매도, 목표 121+8.5 미돌파
    ])
    cost = CostModel(fee_rate=0.0005, slippage=0.001)
    res = run_backtest(candles, vb(), 1_000_000, cost)
    t = res.trades[0]
    assert t.entry_price == pytest.approx(110 * 1.001)
    assert t.cost == pytest.approx(1_000_000)
    qty = 1_000_000 * (1 - 0.0005) / (110 * 1.001)
    assert t.qty == pytest.approx(qty)
    assert t.exit_price == pytest.approx(120 * 0.999)
    assert t.proceeds == pytest.approx(qty * 120 * 0.999 * (1 - 0.0005))
    assert [tr.exit_reason for tr in res.trades] == ["time_exit", "time_exit"]
    assert res.trades[1].entry_price == pytest.approx(130 * 1.001)
    assert res.equity.iloc[-1] == pytest.approx(res.trades[-1].proceeds)


class FixedStopBuy(Strategy):
    """테스트용: 항상 고정 가격 돌파 매수."""

    default_params = {"price": 110.0}

    def generate(self, ctx):
        return [] if ctx.in_position else [Signal(Action.BUY, price=self.params["price"])]


def test_gap_up_fills_at_open():
    candles = make_candles([(100, 105, 95, 100), (130, 135, 128, 133), (133, 134, 132, 133)])
    res = run_backtest(candles, FixedStopBuy(), 1_000_000, NO_COST)
    assert res.trades[0].entry_price == 130  # 목표 110보다 높게 시작했으니 시가에 체결


def test_stop_loss_intrabar_and_gap():
    # 진입 110, 손절 3% = 106.7
    candles = make_candles([(100, 110, 90, 100), (100, 112, 99, 111), (108, 109, 100, 105), (105, 105, 104, 104)])
    res = run_backtest(candles, vb(hold_bars=5), 1_000_000, NO_COST, RiskRules(stop_loss_pct=3))
    t = res.trades[0]
    assert t.exit_reason == "stop_loss" and t.exit_price == pytest.approx(110 * 0.97)

    gap = make_candles([(100, 110, 90, 100), (100, 112, 108, 111), (90, 95, 89, 92), (92, 92, 92, 92)])
    res = run_backtest(gap, vb(hold_bars=5), 1_000_000, NO_COST, RiskRules(stop_loss_pct=3))
    assert res.trades[0].exit_reason == "stop_loss" and res.trades[0].exit_price == 90


def test_entry_bar_uses_close_for_stop():
    # 진입 캔들 저가 99는 손절가 106.7 아래지만 진입 전에 나왔을 수 있으므로 손절로 보지 않는다
    candles = make_candles([(100, 110, 90, 100), (100, 112, 99, 111), (111, 113, 110, 112), (112, 112, 112, 112)])
    res = run_backtest(candles, vb(hold_bars=1), 1_000_000, NO_COST, RiskRules(stop_loss_pct=3))
    assert res.trades[0].exit_reason == "time_exit"
    # 종가가 손절가 아래면 진입 뒤 손절가를 지난 것이 확실하므로 손절
    candles = make_candles([(100, 110, 90, 100), (100, 112, 99, 105), (105, 105, 104, 104)])
    res = run_backtest(candles, vb(hold_bars=1), 1_000_000, NO_COST, RiskRules(stop_loss_pct=3))
    assert res.trades[0].exit_reason == "stop_loss" and res.trades[0].exit_price == pytest.approx(110 * 0.97)


def test_open_fill_uses_full_bar_for_stop():
    # 시가 130에 체결(갭 상승) → 같은 캔들 저가 120은 진입 뒤이므로 손절 (130*0.97=126.1)
    candles = make_candles([(100, 105, 95, 100), (130, 135, 120, 133), (133, 134, 132, 133)])
    res = run_backtest(candles, FixedStopBuy(), 1_000_000, NO_COST, RiskRules(stop_loss_pct=3))
    assert res.trades[0].exit_reason == "stop_loss" and res.trades[0].exit_price == pytest.approx(126.1)


def test_take_profit():
    candles = make_candles([(100, 110, 90, 100), (100, 112, 108, 111), (111, 120, 110, 119), (119, 119, 119, 119)])
    res = run_backtest(candles, vb(hold_bars=5), 1_000_000, NO_COST, RiskRules(take_profit_pct=5))
    assert res.trades[0].exit_reason == "take_profit" and res.trades[0].exit_price == pytest.approx(115.5)


def test_min_order_amount():
    candles = make_candles([(100, 110, 90, 100), (100, 115, 95, 112), (112, 112, 112, 112)])
    res = run_backtest(candles, vb(), 4_000, NO_COST)
    assert res.trades == []


def test_no_lookahead(random_candles):
    """미래 캔들을 바꿔도 그 이전 거래는 똑같아야 한다."""
    cut = 500
    base = run_backtest(random_candles, vb(), 1_000_000)
    altered = random_candles.copy()
    altered.iloc[cut:, :4] *= 1.5
    other = run_backtest(altered, vb(), 1_000_000)
    before = lambda r: [(t.entry_time, t.entry_price, t.exit_price) for t in r.trades if t.exit_time < random_candles.index[cut]]
    assert before(base) == before(other)
    assert base.equity.iloc[: cut - 1].equals(other.equity.iloc[: cut - 1])


def test_bots_are_independent(random_candles):
    """같은 데이터라도 봇마다 예산·포지션이 따로 계산된다."""
    a = run_backtest(random_candles, vb(k=0.5), 1_000_000)
    b = run_backtest(random_candles, vb(k=0.3), 500_000)
    a2 = run_backtest(random_candles, vb(k=0.5), 1_000_000)
    assert a.equity.equals(a2.equity)
    assert a.initial_capital != b.initial_capital and len(a.trades) != len(b.trades)


def test_trailing_stop():
    # 진입 110(돌파) → 최고가 130 → 최고가 대비 -10% = 117 에서 청산
    candles = make_candles([(100, 110, 90, 100), (100, 112, 108, 111), (111, 130, 110, 128),
                            (128, 129, 115, 116), (116, 116, 116, 116)])
    res = run_backtest(candles, vb(hold_bars=10), 1_000_000, NO_COST, RiskRules(trailing_stop_pct=10))
    t = res.trades[0]
    assert t.exit_reason == "trailing_stop" and t.exit_price == pytest.approx(117)


def test_trailing_stop_ignores_entry_bar_high():
    # 진입 캔들 고가 130은 진입 전일 수 있으므로 최고가로 쓰지 않는다 (종가 111까지만)
    candles = make_candles([(100, 110, 90, 100), (100, 130, 108, 111), (111, 112, 105, 106), (106, 106, 106, 106)])
    res = run_backtest(candles, vb(hold_bars=10), 1_000_000, NO_COST, RiskRules(trailing_stop_pct=10))
    assert res.trades[0].exit_reason == "end_of_data"
