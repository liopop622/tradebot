"""캔들 데이터 수집과 로컬 CSV 저장.

DataFrame 형식 (시간순 정렬, 인덱스 = 캔들 시작 시각 UTC):
    open, high, low, close, volume, value
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from tradebot.upbit import UpbitClient

COLUMNS = ["open", "high", "low", "close", "volume", "value"]

INTERVAL_SECONDS = {
    "minute1": 60,
    "minute3": 180,
    "minute5": 300,
    "minute10": 600,
    "minute15": 900,
    "minute30": 1800,
    "minute60": 3600,
    "minute240": 14400,
    "day": 86400,
    "week": 604800,
}

DEFAULT_DATA_DIR = Path("data/candles")


def _to_frame(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="time"))
    df = pd.DataFrame(rows)
    out = pd.DataFrame(
        {
            "open": df["opening_price"].astype(float),
            "high": df["high_price"].astype(float),
            "low": df["low_price"].astype(float),
            "close": df["trade_price"].astype(float),
            "volume": df["candle_acc_trade_volume"].astype(float),
            "value": df["candle_acc_trade_price"].astype(float),
        }
    )
    out.index = pd.to_datetime(df["candle_date_time_utc"], utc=True)
    out.index.name = "time"
    return out[~out.index.duplicated()].sort_index()


def _drop_unclosed(df: pd.DataFrame, interval: str, now: datetime | None = None) -> pd.DataFrame:
    """아직 끝나지 않은 캔들(진행 중인 캔들)은 버린다. 미래 데이터 참조를 막기 위함."""
    now = now or datetime.now(timezone.utc)
    end = df.index + pd.Timedelta(seconds=INTERVAL_SECONDS[interval])
    return df[end <= pd.Timestamp(now)]


def fetch_candles(
    client: UpbitClient,
    market: str,
    interval: str,
    start: datetime,
    end: datetime | None = None,
    *,
    now: datetime | None = None,
) -> pd.DataFrame:
    """[start, end) 구간의 확정된 캔들을 API에서 받아 온다 (200개씩 거꾸로 페이지 이동)."""
    start = _utc(start)
    end = _utc(end) if end else datetime.now(timezone.utc)
    frames: list[pd.DataFrame] = []
    cursor = end
    while cursor > start:
        rows = client.get_candles(market, interval, count=200, to=cursor.strftime("%Y-%m-%dT%H:%M:%SZ"))
        if not rows:
            break
        frame = _to_frame(rows)
        frames.append(frame)
        oldest = frame.index.min().to_pydatetime()
        if oldest >= cursor:  # 진행이 없으면 무한 루프 방지
            break
        cursor = oldest
        if len(rows) < 200:  # 상장 이전까지 도달
            break
    if not frames:
        return _to_frame([])
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated()]
    df = df[(df.index >= pd.Timestamp(start)) & (df.index < pd.Timestamp(end))]
    return _drop_unclosed(df, interval, now)


def csv_path(market: str, interval: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    return Path(data_dir) / f"{market}_{interval}.csv"


def save_candles(df: pd.DataFrame, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path)


def load_candles(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, index_col="time")
    df.index = pd.to_datetime(df.index, utc=True)
    return df[COLUMNS].astype(float).sort_index()


def get_candles_cached(
    client: UpbitClient,
    market: str,
    interval: str,
    start: datetime,
    end: datetime | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> pd.DataFrame:
    """로컬 CSV에 있는 구간은 재사용하고, 모자란 앞뒤 구간만 API로 받아 합쳐 저장한다."""
    start = _utc(start)
    end = _utc(end) if end else datetime.now(timezone.utc)
    path = csv_path(market, interval, data_dir)
    cached = load_candles(path) if path.exists() else _to_frame([])
    step = timedelta(seconds=INTERVAL_SECONDS[interval])
    parts = [cached]
    if cached.empty:
        parts.append(fetch_candles(client, market, interval, start, end))
    else:
        first, last = cached.index.min().to_pydatetime(), cached.index.max().to_pydatetime()
        if start < first:
            parts.append(fetch_candles(client, market, interval, start, first))
        if end > last + step:
            parts.append(fetch_candles(client, market, interval, last + step, end))
    merged = pd.concat([p for p in parts if not p.empty]) if any(not p.empty for p in parts) else cached
    merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    if len(merged) != len(cached):
        save_candles(merged, path)
    return merged[(merged.index >= pd.Timestamp(start)) & (merged.index < pd.Timestamp(end))]


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
