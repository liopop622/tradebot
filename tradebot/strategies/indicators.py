"""지표 계산 (확정된 캔들만 넣어 쓴다)."""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(series: pd.Series, n: int) -> float:
    return float(series.iloc[-n:].mean())


RSI_LOOKBACK_FACTOR = 20  # RSI 계산에 쓰는 최근 구간 = period × 20


def rsi(closes: pd.Series, period: int = 14) -> float:
    """Wilder 방식 RSI의 마지막 값. 데이터가 period+1개 미만이면 NaN."""
    if len(closes) < period + 1:
        return float("nan")
    # Wilder 평균은 오래된 값의 영향이 지수적으로 줄어들므로 최근 구간만 써도 값이 같아진다 (속도용)
    closes = closes.iloc[-(period * RSI_LOOKBACK_FACTOR + 1):]
    delta = closes.diff().dropna()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean().iloc[-1]
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return float(100 - 100 / (1 + avg_gain / avg_loss))


def rsi_series(closes: pd.Series, period: int = 14) -> pd.Series:
    """Wilder 방식 RSI 전체 시계열 (i번째 값은 i번째 종가까지 사용)."""
    delta = closes.diff()
    avg_gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    out = 100 - 100 / (1 + avg_gain / avg_loss)
    out = out.where(avg_loss != 0, np.where(avg_gain > 0, 100.0, 50.0))
    return out.where(avg_gain.notna())
