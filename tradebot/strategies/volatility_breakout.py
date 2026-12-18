"""변동성 돌파 전략.

- 목표가 = 이번 캔들 시가 + (직전 캔들 고가 − 저가) × k
- 가격이 목표가를 넘으면 목표가에 매수
- 다음 캔들 시가에 매도 (보유 기간 hold_bars 개 캔들)
- 선택: ma_period > 0 이면 시가가 직전 종가 이동평균보다 높을 때만 매수 (상승 추세 필터)
"""

from __future__ import annotations

from .base import Action, BarContext, Signal, Strategy, register


@register("volatility_breakout")
class VolatilityBreakout(Strategy):
    default_params = {"k": 0.5, "ma_period": 0, "hold_bars": 1}

    @property
    def min_history(self) -> int:
        return max(1, int(self.params["ma_period"]))

    def generate(self, ctx: BarContext) -> list[Signal]:
        signals: list[Signal] = []
        in_position = ctx.in_position
        if in_position and ctx.bars_held >= int(self.params["hold_bars"]):
            signals.append(Signal(Action.SELL, reason="time_exit"))
            in_position = False

        if not in_position:
            prev = ctx.history.iloc[-1]
            target = ctx.open + (prev["high"] - prev["low"]) * float(self.params["k"])
            ma_period = int(self.params["ma_period"])
            if ma_period > 0:
                ma = ctx.history["close"].iloc[-ma_period:].mean()
                if ctx.open <= ma:
                    return signals
            signals.append(Signal(Action.BUY, price=target, reason="breakout"))
        return signals
