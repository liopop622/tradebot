from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from tradebot.backtest import CostModel, RiskRules
from tradebot.bots import BotConfig
from tradebot.paper import PaperTrader, summarize

UTC = timezone.utc


def row(t, o, h, l, c):
    return {"candle_date_time_utc": t.strftime("%Y-%m-%dT%H:%M:%S"), "opening_price": o, "high_price": h,
            "low_price": l, "trade_price": c, "candle_acc_trade_volume": 1.0, "candle_acc_trade_price": c}


class FakeClient:
    """일봉·1시간봉을 시간 함수로 만들어 주는 가짜 업비트."""

    def __init__(self, daily, hourly, price):
        self.daily, self.hourly, self.price = daily, hourly, price  # dict[datetime] -> (o,h,l,c)

    def get_ticker(self, market):
        return [{"trade_price": self.price}]

    def get_candles(self, market, interval, count=200, to=None):
        to_dt = datetime.strptime(to, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        src = self.daily if interval == "day" else self.hourly
        rows = [row(t, *v) for t, v in sorted(src.items(), reverse=True) if t < to_dt]
        return rows[:count]


def bot(**risk):
    return BotConfig("T", "KRW-ETH", "day", 100_000, "ma_cross", {"short": 2, "long": 3},
                     RiskRules(**{"position_pct": 30, **risk}))


def days(closes, start=datetime(2026, 1, 1, tzinfo=UTC)):
    return {start + timedelta(days=i): (c, c, c, c) for i, c in enumerate(closes)}


NO_COST = CostModel(0.0, 0.0)


def test_buy_on_golden_cross_then_no_repeat(tmp_path):
    d = days([100, 100, 100, 110, 120])  # 1/1~1/5 확정
    now = datetime(2026, 1, 6, 0, 5, tzinfo=UTC)
    c = FakeClient(d, {}, price=121)
    pt = PaperTrader(bot(), NO_COST, c, tmp_path)
    r = pt.run_once(now)
    assert any("매수 30,000원" in e for e in r.events)
    assert r.equity == pytest.approx(100_000)
    # 같은 날 다시 실행해도 또 사지 않는다
    r2 = pt.run_once(now + timedelta(minutes=60))
    assert not any("매수" in e for e in r2.events)


def test_trailing_stop_from_hourly_candles(tmp_path):
    d = days([100, 100, 100, 110, 120])
    now = datetime(2026, 1, 6, 0, 5, tzinfo=UTC)
    c = FakeClient(d, {}, price=100)
    pt = PaperTrader(bot(trailing_stop_pct=10), NO_COST, c, tmp_path)
    pt.run_once(now)  # 100 에 매수
    # 01:00 캔들 최고 120 → 02:00 캔들 저가 105 (120*0.9=108 아래) → 108 에 청산
    c.hourly = {datetime(2026, 1, 6, 0, tzinfo=UTC): (100, 101, 99, 100),   # 진입 전 시작 → 무시
                datetime(2026, 1, 6, 1, tzinfo=UTC): (100, 120, 100, 119),
                datetime(2026, 1, 6, 2, tzinfo=UTC): (119, 119, 105, 106)}
    c.price = 106
    r = pt.run_once(datetime(2026, 1, 6, 3, 5, tzinfo=UTC))
    assert any("trailing_stop" in e and "108" in e for e in r.events)
    trades = pd.read_csv(tmp_path / "trades.csv")
    assert trades["reason"].tolist() == ["trailing_stop"]
    assert trades["pnl"].iloc[0] == pytest.approx(30_000 * 0.08)


def test_sell_on_dead_cross_with_costs(tmp_path):
    cost = CostModel(0.0005, 0.0005)
    d = days([100, 100, 100, 110, 120])
    c = FakeClient(d, {}, price=120)
    pt = PaperTrader(bot(), cost, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))
    c.daily = days([100, 100, 100, 110, 120, 90, 80])
    c.price = 80
    r = pt.run_once(datetime(2026, 1, 8, 0, 5, tzinfo=UTC))
    assert any("매도(dead_cross)" in e for e in r.events)
    t = pd.read_csv(tmp_path / "trades.csv").iloc[0]
    assert t["fees"] > 0 and t["slippage_cost"] > 0 and t["pnl"] < 0
    md = summarize(tmp_path)
    assert "| T |" in md and "1회" in md
    assert len(pd.read_csv(tmp_path / "equity.csv")) == 2  # 하루 한 줄


def vb_bot():
    return BotConfig("V", "KRW-ETH", "day", 100_000, "volatility_breakout", {"k": 0.5}, RiskRules(position_pct=30))


def test_breakout_uses_candle_open_and_fills_later(tmp_path):
    d = days([100, 100, 100, 100, 100])  # 1/5 범위 0 → 아래에서 직접 지정
    d[datetime(2026, 1, 5, tzinfo=UTC)] = (100, 120, 100, 110)  # 범위 20 → 목표 = 시가 + 10
    d[datetime(2026, 1, 6, tzinfo=UTC)] = (108, 108, 108, 108)  # 진행 중 캔들 (시가 108)
    c = FakeClient(d, {}, price=111)  # 현재가 111 < 목표 118
    pt = PaperTrader(vb_bot(), NO_COST, c, tmp_path)
    r = pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))
    assert any("목표 118" in e for e in r.events)  # 현재가가 아니라 캔들 시가 108 기준
    # 같은 날 02시 캔들에서 120 까지 올라 체결
    c.hourly = {datetime(2026, 1, 6, 1, tzinfo=UTC): (111, 115, 110, 114),
                datetime(2026, 1, 6, 2, tzinfo=UTC): (114, 120, 113, 119)}
    c.price = 119
    r = pt.run_once(datetime(2026, 1, 6, 3, 5, tzinfo=UTC))
    assert any("돌파 매수 체결" in e for e in r.events) and any("@ 118" in e for e in r.events)


# ------------------------------------------------------------ 손실 한도 (SPEC F5)
def limit_bot(**risk):
    return BotConfig("L", "KRW-ETH", "day", 30_000, "ma_cross", {"short": 2, "long": 3},
                     RiskRules(**{"position_pct": 100, "daily_loss_pct": 5, "max_loss_pct": 20, **risk}))


def test_daily_loss_limit_blocks_buys_until_next_kst_day(tmp_path):
    from tradebot.paper import load_state, save_state
    d = days([100, 100, 100, 110, 120])
    c = FakeClient(d, {}, price=100)
    pt = PaperTrader(limit_bot(), NO_COST, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))  # 한국시간 1/6 09:05, 30,000원어치 매수 @100
    # 같은 날 가격이 94 로 → 1,800원 손실 (예산 5% = 1,500원 초과)
    c.price = 94
    r = pt.run_once(datetime(2026, 1, 6, 5, 5, tzinfo=UTC))
    assert any("일일 손실 한도" in e for e in r.events)
    s = load_state(pt.state_path, pt.bot, datetime(2026, 1, 6, tzinfo=UTC))
    assert s.buy_blocked_day == "2026-01-06" and s.in_position  # 보유 코인은 팔지 않음
    # 같은 날 손절로 팔린 뒤 매수 신호가 와도 사지 않는다
    s.qty, s.cash = 0.0, 28_200
    s.last_bar = None
    save_state(pt.state_path, s)
    r = pt.run_once(datetime(2026, 1, 6, 6, 5, tzinfo=UTC))
    assert any("매수 신호 무시" in e for e in r.events)
    assert not any("일일 손실 한도" in e for e in r.events)  # 알림은 한 번만
    # 한국시간 다음 날(1/7 0시 = UTC 1/6 15시) 이후엔 다시 산다
    s = load_state(pt.state_path, pt.bot, datetime(2026, 1, 6, tzinfo=UTC))
    s.last_bar = None
    save_state(pt.state_path, s)
    r = pt.run_once(datetime(2026, 1, 6, 15, 5, tzinfo=UTC))
    assert any(e.startswith("매수") for e in r.events)


def test_daily_loss_uses_previous_day_close_as_baseline(tmp_path):
    from tradebot.paper import load_state
    d = days([100, 100, 100, 110, 120])
    c = FakeClient(d, {}, price=100)
    pt = PaperTrader(limit_bot(), NO_COST, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))  # 매수 @100
    c.price = 97  # 전날 3% 하락 → 한도 미달
    r = pt.run_once(datetime(2026, 1, 6, 14, 5, tzinfo=UTC))  # 한국시간 1/6 23:05
    assert not any("손실 한도" in e for e in r.events)
    c.price = 94  # 다음 날 97 → 94: 하루 손실 3%뿐 (누적 6%) → 걸리지 않음
    r = pt.run_once(datetime(2026, 1, 6, 16, 5, tzinfo=UTC))
    assert not any("손실 한도" in e for e in r.events)
    assert load_state(pt.state_path, pt.bot, datetime(2026, 1, 6, tzinfo=UTC)).buy_blocked_day is None


def test_max_loss_limit_stops_buying_but_keeps_position(tmp_path):
    from tradebot.paper import load_state, save_state, status_text
    d = days([100, 100, 100, 110, 120])
    c = FakeClient(d, {}, price=100)
    pt = PaperTrader(limit_bot(daily_loss_pct=None, stop_loss_pct=30), NO_COST, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))  # 30,000원어치 매수 @100
    c.price = 80  # 평가 24,000원 → 누적 손실 6,000원 = 20%
    r = pt.run_once(datetime(2026, 1, 6, 1, 5, tzinfo=UTC))
    assert any("누적 손실 한도" in e for e in r.events)
    assert not (tmp_path / "trades.csv").exists()  # 바로 팔지 않음
    s = load_state(pt.state_path, pt.bot, datetime(2026, 1, 6, tzinfo=UTC))
    assert s.loss_stopped_at and s.in_position
    assert "누적 손실 한도로 정지" in status_text(tmp_path, {"KRW-ETH": 80}, {"L": "KRW-ETH"}, "실행 중")
    # 매도 신호(데드 크로스)는 그대로 따른다
    c.daily = days([100, 100, 100, 110, 120, 80, 70])
    c.price = 70
    r = pt.run_once(datetime(2026, 1, 8, 0, 5, tzinfo=UTC))
    assert any("매도(dead_cross)" in e for e in r.events)
    # 며칠 뒤 가격이 올라 매수 신호가 와도 사지 않고, 알림도 다시 보내지 않는다
    s = load_state(pt.state_path, pt.bot, datetime(2026, 1, 6, tzinfo=UTC))
    c.daily = days([100, 100, 100, 110, 120, 80, 70, 90, 130])
    c.price = 130
    r = pt.run_once(datetime(2026, 1, 10, 0, 5, tzinfo=UTC))
    assert any("매수 신호 무시" in e for e in r.events)
    assert not any(e.startswith("매수") or "누적 손실 한도" in e for e in r.events)


def test_no_loss_limits_when_not_configured(tmp_path):
    d = days([100, 100, 100, 110, 120])
    c = FakeClient(d, {}, price=100)
    pt = PaperTrader(limit_bot(daily_loss_pct=None, max_loss_pct=None), NO_COST, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))
    c.price = 50
    r = pt.run_once(datetime(2026, 1, 6, 1, 5, tzinfo=UTC))
    assert r.events == []


def test_loss_limit_rechecked_after_strategy_sell(tmp_path):
    """매도 비용으로 한도를 넘으면 같은 캔들의 매수 신호로 다시 사지 않는다."""
    from tradebot.paper import load_state, save_state
    from tradebot.strategies import Action, Signal
    cost = CostModel(0.01, 0.0)  # 수수료 1%
    pt = PaperTrader(limit_bot(), cost, FakeClient(days([100] * 5), {}, price=100), tmp_path)
    s = load_state(pt.state_path, pt.bot, datetime(2026, 1, 6, tzinfo=UTC))
    # 30,000원 → 평가 28,600 (손실 1,400 < 1,500). 매도 수수료 1%로 실제 손실 1,686
    s.qty, s.cash, s.entry_price, s.cost, s.day, s.day_start_equity, s.last_equity = 286.0, 0.0, 100.0, 30_000, \
        "2026-01-06", 30_000, 30_000
    s.entry_time = "2026-01-05T00:00:00+00:00"
    save_state(pt.state_path, s)
    pt.client.price = 100

    class SellThenBuy:
        warmup = 1
        def on_bar(self, ctx):
            return [Signal(Action.SELL, reason="x"), Signal(Action.BUY)]

    pt.bot = BotConfig("L", "KRW-ETH", "day", 30_000, "ma_cross", {"short": 2, "long": 3}, pt.bot.risk)
    object.__setattr__(pt.bot, "build_strategy", lambda: SellThenBuy())  # noqa: B010
    r = pt.run_once(datetime(2026, 1, 6, 1, 5, tzinfo=UTC))
    assert any("일일 손실 한도" in e for e in r.events)
    assert not any(e.startswith("매수") for e in r.events)


def test_paper_config_has_hourly_test_bot():
    from tradebot.bots import load_config
    cfg = load_config("config/paper.yaml")
    assert cfg.mode == "paper"
    assert [b.name for b in cfg.bots] == ["ETH_MA_SAFE", "BTC_TEST_1H"]
    b = cfg.bot("BTC_TEST_1H")
    assert b.interval == "minute60" and b.risk.daily_loss_pct == 2 and b.risk.max_loss_pct == 10


def test_hourly_bot_trades_each_new_hour(tmp_path):
    """1시간봉 봇: 새 1시간봉마다 전략을 돌려 사고판다. 두 봇이 같은 기록 폴더를 써도 서로 섞이지 않는다."""
    start = datetime(2026, 1, 6, 0, tzinfo=UTC)
    h = {start + timedelta(hours=i): (c, c, c, c) for i, c in enumerate([100, 100, 100, 110, 120])}
    c = FakeClient(days([100, 100, 100, 100, 100]), h, price=121)
    hourly = BotConfig("H", "KRW-BTC", "minute60", 100_000, "ma_cross", {"short": 2, "long": 3},
                       RiskRules(position_pct=50))
    daily = PaperTrader(bot(), NO_COST, c, tmp_path)
    pt = PaperTrader(hourly, NO_COST, c, tmp_path)
    r = pt.run_once(datetime(2026, 1, 6, 5, 17, tzinfo=UTC))
    assert any("매수 50,000원" in e for e in r.events)
    assert not any("매수" in e for e in daily.run_once(datetime(2026, 1, 6, 5, 17, tzinfo=UTC)).events)
    # 같은 시간 안에 다시 돌려도 그대로, 다음 시간에 하락 교차가 나오면 판다
    assert not pt.run_once(datetime(2026, 1, 6, 5, 40, tzinfo=UTC)).events
    h.update({start + timedelta(hours=5): (121, 121, 119, 119), start + timedelta(hours=6): (119, 119, 80, 80)})
    c.price = 80
    r = pt.run_once(datetime(2026, 1, 6, 7, 17, tzinfo=UTC))
    assert any("dead_cross" in e for e in r.events)
    assert set(pd.read_csv(tmp_path / "trades.csv")["bot"]) == {"H"}
    assert {p.name for p in tmp_path.glob("*.state.json")} == {"H.state.json", "T.state.json"}


def test_error_after_sell_does_not_duplicate_trade(tmp_path):
    """매도 뒤 시세 조회가 실패하면 아무것도 저장하지 않고, 다음 실행에서 한 번만 기록한다."""
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=100)
    pt = PaperTrader(bot(trailing_stop_pct=10), NO_COST, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))
    c.hourly = {datetime(2026, 1, 6, 1, tzinfo=UTC): (100, 100, 80, 85)}
    c.price = 85
    ok = c.get_candles

    def daily_fails(market, interval, count=200, to=None):
        if interval == "day":
            raise RuntimeError("network")
        return ok(market, interval, count, to)

    c.get_candles = daily_fails
    with pytest.raises(RuntimeError):
        pt.run_once(datetime(2026, 1, 6, 3, 5, tzinfo=UTC))
    assert not (tmp_path / "trades.csv").exists()
    c.get_candles = ok
    pt.run_once(datetime(2026, 1, 6, 4, 5, tzinfo=UTC))
    assert pd.read_csv(tmp_path / "trades.csv")["pnl"].tolist() == [pytest.approx(-3000)]


@pytest.mark.parametrize("candle, price, reason", [
    ((100, 107, 99, 106), 105, "take_profit"),   # 캔들 중간에 닿으면 익절가
    ((110, 112, 109, 111), 110, "take_profit"),  # 갭 상승이면 시가
    ((100, 107, 90, 100), 95, "stop_loss"),      # 둘 다 닿으면 손절 우선
])
def test_take_profit(tmp_path, candle, price, reason):
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=100)
    pt = PaperTrader(bot(stop_loss_pct=5, take_profit_pct=5), NO_COST, c, tmp_path)
    pt.run_once(datetime(2026, 1, 6, 0, 5, tzinfo=UTC))
    c.hourly = {datetime(2026, 1, 6, 1, tzinfo=UTC): candle}
    pt.run_once(datetime(2026, 1, 6, 3, 5, tzinfo=UTC))
    t = pd.read_csv(tmp_path / "trades.csv").iloc[0]
    assert t["reason"] == reason and t["exit_price"] == pytest.approx(price)
