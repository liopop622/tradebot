"""전략 공통 인터페이스와 등록소.

전략은 매 캔들이 열릴 때 호출된다. 전략이 볼 수 있는 것은
- history: 이미 확정된(끝난) 캔들들
- open:    지금 막 열린 캔들의 시가
- 현재 포지션 정보
뿐이므로, 구조적으로 미래 데이터를 참조할 수 없다.
백테스트·모의 거래·실거래가 모두 같은 on_bar() 를 호출한다.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, ClassVar

import numpy as np
import pandas as pd


class Action(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class Signal:
    """주문 의도.

    price가 없으면 지금(캔들 시가)에 시장가로 체결한다.
    BUY에 price가 있으면 '돌파 매수(stop 주문)': 가격이 price 이상으로 오르면 그 가격에 매수.
    """

    action: Action
    price: float | None = None
    reason: str = ""


@dataclass(frozen=True)
class BarContext:
    time: pd.Timestamp  # 지금 열린 캔들의 시작 시각
    open: float  # 지금 열린 캔들의 시가
    history: pd.DataFrame  # 확정된 캔들 (open, high, low, close, volume, value)
    in_position: bool
    entry_price: float | None = None
    bars_held: int = 0
    i: int = -1  # 엔진이 prepare() 한 캔들 표에서 지금 캔들의 위치 (-1 = 모름)


# 모든 전략에 공통으로 붙는 파라미터
COMMON_PARAMS: dict[str, Any] = {
    # 하락장 필터: 0보다 크면 직전 종가가 최근 trend_ma개 종가 평균보다 높을 때만 신규 매수
    "trend_ma": 0,
}


class Strategy(ABC):
    name: ClassVar[str] = ""
    default_params: ClassVar[dict[str, Any]] = {}

    def __init__(self, **params: Any):
        allowed = {**COMMON_PARAMS, **self.default_params}
        unknown = set(params) - set(allowed)
        if unknown:
            raise ValueError(f"{self.name}: 알 수 없는 파라미터 {sorted(unknown)}")
        self.params: dict[str, Any] = {**allowed, **params}

    @property
    def min_history(self) -> int:
        """전략 자체 신호 계산에 필요한 최소 확정 캔들 수."""
        return 1

    @property
    def warmup(self) -> int:
        return max(self.min_history, int(self.params["trend_ma"]))

    def features(self, candles: pd.DataFrame) -> dict[str, np.ndarray]:
        """지표를 한 번에 계산해 둔다 (속도용). 반환하는 배열의 i번째 값은 반드시 i번째 캔들
        이전(0..i-1)의 확정된 데이터만으로 계산해야 한다. 보통 계산 후 .shift(1) 하면 된다."""
        return {}

    @abstractmethod
    def generate(self, ctx: BarContext) -> list[Signal]:
        """전략 고유 규칙. 실행할 주문 의도를 순서대로 반환 (없으면 빈 리스트).
        지표 값은 self.value(ctx, "이름") 으로 읽는다."""

    def prepare(self, candles: pd.DataFrame) -> None:
        """엔진이 백테스트 시작 전에 한 번 호출한다."""
        f = self.features(candles)
        n = int(self.params["trend_ma"])
        if n > 0:
            close = candles["close"]
            f["_downtrend"] = (close <= close.rolling(n).mean()).shift(1, fill_value=False).to_numpy(bool)
        self._features = f
        self._prepared_len = len(candles)

    def value(self, ctx: BarContext, name: str) -> float:
        return float(self._features[name][ctx.i])

    def on_bar(self, ctx: BarContext) -> list[Signal]:
        """캔들이 열릴 때 엔진이 호출한다. 공통 필터를 적용한 뒤 신호를 돌려준다."""
        if ctx.i < 0:
            # prepare 없이 호출된 경우 (실시간 운용 등): 지금까지의 캔들 + 현재 캔들 자리로 계산
            ctx = replace(ctx, i=len(ctx.history))
            current = pd.DataFrame({"open": [ctx.open]}, index=[ctx.time]).reindex(columns=ctx.history.columns)
            self.prepare(pd.concat([ctx.history, current]))
        signals = self.generate(ctx)
        if "_downtrend" in self._features and self._features["_downtrend"][ctx.i]:
            signals = [s for s in signals if s.action is not Action.BUY]
        return signals

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.params})"


_REGISTRY: dict[str, type[Strategy]] = {}


def register(name: str):
    def deco(cls: type[Strategy]) -> type[Strategy]:
        if name in _REGISTRY:
            raise ValueError(f"전략 이름 중복: {name}")
        cls.name = name
        _REGISTRY[name] = cls
        return cls

    return deco


def create_strategy(name: str, params: dict[str, Any] | None = None) -> Strategy:
    if name not in _REGISTRY:
        raise ValueError(f"등록되지 않은 전략: {name} (가능: {', '.join(sorted(_REGISTRY))})")
    return _REGISTRY[name](**(params or {}))


def registered_strategies() -> list[str]:
    return sorted(_REGISTRY)
