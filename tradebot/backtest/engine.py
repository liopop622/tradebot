"""단순 백테스트 엔진 (롱 전용, 한 번에 포지션 하나).

체결 규칙
- 시장가 신호(price 없음): 캔들 시가에 체결
- 돌파 매수(BUY + price): 캔들 고가 >= price 이면 max(price, 시가)에 체결 (갭 상승이면 시가)
- 손절/익절(RiskRules): 손절가·익절가에 체결, 갭으로 넘어가면 시가. 같은 캔들에서 둘 다
  닿으면 손절을 먼저 본다 (보수적 가정). 
  캔들 중간에 진입했으면 고가·저가가 진입 전에 나왔는지 알 수 없으므로 종가로만 판단한다
  (종가가 손절가 이하면 진입 뒤 손절가를 지났다는 것이 확실하므로 손절가에 청산).
  시가에 진입했으면 그 캔들의 고가·저가는 모두 진입 뒤이므로 보통 캔들처럼 판단한다.
- 모든 체결에 슬리피지(불리한 방향)와 수수료(매수·매도 양쪽)를 적용한다.
- 업비트 최소 주문 금액(5,000원) 미만 매수는 하지 않는다.
- 데이터 끝에 남은 포지션은 마지막 종가에 청산한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from tradebot.strategies import Action, BarContext, Strategy

MIN_ORDER_KRW = 5000.0


@dataclass(frozen=True)
class CostModel:
    fee_rate: float = 0.0005  # 업비트 KRW 마켓 기본 0.05%
    slippage: float = 0.0005  # 0.05% (호가창 실측 최대값 기준)


@dataclass(frozen=True)
class RiskRules:
    stop_loss_pct: float | None = None  # 예: 3 -> 진입가 대비 -3%
    take_profit_pct: float | None = None  # 예: 5 -> 진입가 대비 +5%
    trailing_stop_pct: float | None = None  # 예: 10 -> 보유 중 최고가 대비 -10%에서 매도
    position_pct: float = 100.0  # 매수 시 현재 현금의 몇 %를 쓸지
    # 아래 두 한도는 모의·실거래 실행에서만 쓴다 (백테스트 엔진은 적용하지 않음, SPEC F5).
    daily_loss_pct: float | None = None  # 예: 5 -> 하루(한국시간) 손실이 예산의 5% 이상이면 그날 새 매수 중단
    max_loss_pct: float | None = None  # 예: 20 -> 누적 손실이 예산의 20%에 닿으면 그 봇은 새 매수 영구 중단

    def __post_init__(self) -> None:
        """잘못된 값(음수, 100% 초과 등)은 조용히 넘기지 않고 바로 오류로 알린다. None 은 '사용 안 함'."""
        if not 0 < self.position_pct <= 100:
            raise ValueError(f"position_pct 는 0보다 크고 100 이하여야 합니다: {self.position_pct}")
        for key in ("stop_loss_pct", "trailing_stop_pct", "daily_loss_pct", "max_loss_pct"):
            value = getattr(self, key)
            if value is not None and not 0 < value < 100:
                raise ValueError(f"{key} 는 0보다 크고 100보다 작아야 합니다: {value}")
        if self.take_profit_pct is not None and not self.take_profit_pct > 0:
            raise ValueError(f"take_profit_pct 는 0보다 커야 합니다: {self.take_profit_pct}")


@dataclass
class Trade:
    entry_time: pd.Timestamp
    entry_price: float  # 슬리피지 반영 체결가
    qty: float
    cost: float  # 수수료 포함 투입 금액
    exit_time: pd.Timestamp | None = None
    exit_price: float | None = None
    proceeds: float | None = None  # 수수료 차감 후 회수 금액
    exit_reason: str = ""
    fees: float = 0.0  # 매수·매도 수수료 합계 (원)
    slippage_cost: float = 0.0  # 슬리피지로 불리하게 체결된 금액 합계 (원)
    peak: float = 0.0  # 보유 중 확정된 최고가 (추적 손절 기준)

    @property
    def pnl(self) -> float:
        return (self.proceeds or 0.0) - self.cost

    @property
    def return_pct(self) -> float:
        return self.pnl / self.cost * 100


@dataclass
class BacktestResult:
    trades: list[Trade]
    equity: pd.Series  # 캔들 종가 기준 평가 금액
    initial_capital: float
    prices: pd.Series  # 같은 구간 종가 (단순 보유 비교용)
    interval: str = "day"
    params: dict = field(default_factory=dict)
    held_at_open: pd.Series | None = None  # 캔들마다 시가의 매매 판단 직후 보유 여부 (모의 거래와 비교용)


def run_backtest(
    candles: pd.DataFrame,
    strategy: Strategy,
    initial_capital: float,
    cost: CostModel = CostModel(),
    risk: RiskRules = RiskRules(),
    *,
    start: pd.Timestamp | None = None,
    interval: str = "day",
) -> BacktestResult:
    """candles: open/high/low/close 컬럼, 시간순. start 이전 캔들은 지표 계산(워밍업)에만 쓴다."""
    if candles.empty:
        raise ValueError("캔들 데이터가 비어 있습니다.")
    times = candles.index
    o, h, l, c = (candles[col].to_numpy(float) for col in ("open", "high", "low", "close"))

    first = strategy.warmup
    if start is not None:
        first = max(first, int(times.searchsorted(pd.Timestamp(start))))
    if first >= len(candles):
        raise ValueError("워밍업 이후 남은 캔들이 없습니다.")

    strategy.prepare(candles)
    cash = float(initial_capital)
    trades: list[Trade] = []
    open_trade: Trade | None = None
    entry_bar = -1
    entry_at_open = False  # 시가에 체결됐으면 그 캔들의 고가·저가는 모두 진입 뒤에 나온 것
    equity = []
    held = []

    def buy(i: int, raw_price: float) -> None:
        nonlocal cash, open_trade, entry_bar, entry_at_open
        amount = cash * risk.position_pct / 100
        if amount < MIN_ORDER_KRW:
            return
        price = raw_price * (1 + cost.slippage)
        fee = amount * cost.fee_rate
        qty = (amount - fee) / price
        cash -= amount
        open_trade = Trade(times[i], price, qty, amount, fees=fee, slippage_cost=qty * (price - raw_price))
        entry_bar = i
        entry_at_open = raw_price == o[i]

    def sell(i: int, raw_price: float, reason: str) -> None:
        nonlocal cash, open_trade
        assert open_trade is not None
        price = raw_price * (1 - cost.slippage)
        gross = open_trade.qty * price
        fee = gross * cost.fee_rate
        proceeds = gross - fee
        cash += proceeds
        open_trade.fees += fee
        open_trade.slippage_cost += open_trade.qty * (raw_price - price)
        open_trade.exit_time, open_trade.exit_price = times[i], price
        open_trade.proceeds, open_trade.exit_reason = proceeds, reason
        trades.append(open_trade)
        open_trade = None

    for i in range(first, len(candles)):
        # 1) 손절/익절: 이전 캔들부터 들고 있던 포지션은 시가 갭부터 확인
        if open_trade is not None:
            _check_risk(i, o, h, l, c, open_trade, risk, sell, mode="gap")

        # 2) 전략 신호 (확정된 캔들 + 현재 시가만 전달)
        ctx = BarContext(
            time=times[i],
            open=o[i],
            history=candles.iloc[:i],
            in_position=open_trade is not None,
            entry_price=open_trade.entry_price if open_trade else None,
            bars_held=(i - entry_bar) if open_trade else 0,
            i=i,
        )
        for sig in strategy.on_bar(ctx):
            if sig.action is Action.SELL and open_trade is not None:
                sell(i, o[i], sig.reason or "signal")
            elif sig.action is Action.BUY and open_trade is None:
                if sig.price is None:
                    buy(i, o[i])
                elif h[i] >= sig.price:
                    buy(i, max(sig.price, o[i]))

        held.append(open_trade is not None)

        # 3) 이번 캔들 안에서 손절/익절 (진입 캔들 포함)
        if open_trade is not None:
            _check_risk(i, o, h, l, c, open_trade, risk, sell,
                        mode="entry_bar" if entry_bar == i and not entry_at_open else "intrabar")

        # 4) 추적 손절 기준 최고가 갱신. 캔들 중간 진입이면 진입 뒤 확실한 가격(종가)만 반영
        if open_trade is not None:
            seen_high = c[i] if (entry_bar == i and not entry_at_open) else h[i]
            open_trade.peak = max(open_trade.peak, seen_high, open_trade.entry_price)

        equity.append(cash + (open_trade.qty * c[i] if open_trade else 0.0))

    if open_trade is not None:
        last = len(candles) - 1
        sell(last, c[last], "end_of_data")
        equity[-1] = cash

    eq = pd.Series(equity, index=times[first:], name="equity")
    return BacktestResult(trades, eq, float(initial_capital), candles["close"].iloc[first:], interval, dict(strategy.params),
                          pd.Series(held, index=times[first:], name="held"))


def _check_risk(i, o, h, l, c, trade: Trade, risk: RiskRules, sell, *, mode: str) -> None:
    # 손절·익절 기준가는 슬리피지 반영 체결가
    ref = trade.entry_price
    stop = ref * (1 - risk.stop_loss_pct / 100) if risk.stop_loss_pct else None
    stop_reason = "stop_loss"
    if risk.trailing_stop_pct and trade.peak > 0:
        trail = trade.peak * (1 - risk.trailing_stop_pct / 100)
        if stop is None or trail > stop:
            stop, stop_reason = trail, "trailing_stop"
    take = ref * (1 + risk.take_profit_pct / 100) if risk.take_profit_pct else None
    if mode == "gap":
        low, high, stop_px, take_px = o[i], o[i], o[i], o[i]
    elif mode == "entry_bar":
        low, high, stop_px, take_px = c[i], c[i], stop, take
    else:
        low, high, stop_px, take_px = l[i], h[i], stop, take
    if stop is not None and low <= stop:
        sell(i, stop_px, stop_reason)
    elif take is not None and high >= take:
        sell(i, take_px, "take_profit")
