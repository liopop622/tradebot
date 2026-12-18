"""RSI 반등 전략.

- RSI가 buy_below 아래(과매도)면 다음 캔들 시가에 매수
- RSI가 sell_above 위(과매수)면 다음 캔들 시가에 매도
"""

from __future__ import annotations

import math

from .base import Action, BarContext, Signal, Strategy, register
from .indicators import RSI_LOOKBACK_FACTOR, rsi_series


@register("rsi")
class RSIReversion(Strategy):
    default_params = {"period": 14, "buy_below": 30.0, "sell_above": 70.0}

    @property
    def min_history(self) -> int:
        # Wilder 평균이 안정되도록 indicators.rsi 가 쓰는 구간만큼 확보
        return int(self.params["period"]) * RSI_LOOKBACK_FACTOR + 1

    def features(self, candles):
        return {"rsi": rsi_series(candles["close"], int(self.params["period"])).shift(1).to_numpy(float)}

    def generate(self, ctx: BarContext) -> list[Signal]:
        value = self.value(ctx, "rsi")
        if math.isnan(value):
            return []
        if not ctx.in_position and value < float(self.params["buy_below"]):
            return [Signal(Action.BUY, reason=f"rsi_{value:.0f}")]
        if ctx.in_position and value > float(self.params["sell_above"]):
            return [Signal(Action.SELL, reason=f"rsi_{value:.0f}")]
        return []
