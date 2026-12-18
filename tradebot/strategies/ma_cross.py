"""이동평균 교차 전략.

- 단기 이동평균(short)이 장기 이동평균(long)보다 위면 매수 상태, 아래면 매도.
- 확정된 종가로 계산하고, 다음 캔들 시가에 체결한다.
"""

from __future__ import annotations

from .base import Action, BarContext, Signal, Strategy, register


@register("ma_cross")
class MovingAverageCross(Strategy):
    default_params = {"short": 20, "long": 60}

    def __init__(self, **params):
        super().__init__(**params)
        if int(self.params["short"]) >= int(self.params["long"]):
            raise ValueError("ma_cross: short 는 long 보다 작아야 합니다.")

    @property
    def min_history(self) -> int:
        return int(self.params["long"])

    def features(self, candles):
        close = candles["close"]
        return {
            "short": close.rolling(int(self.params["short"])).mean().shift(1).to_numpy(float),
            "long": close.rolling(int(self.params["long"])).mean().shift(1).to_numpy(float),
        }

    def generate(self, ctx: BarContext) -> list[Signal]:
        short, long = self.value(ctx, "short"), self.value(ctx, "long")
        if not ctx.in_position and short > long:
            return [Signal(Action.BUY, reason="golden_cross")]
        if ctx.in_position and short < long:
            return [Signal(Action.SELL, reason="dead_cross")]
        return []
