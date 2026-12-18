from datetime import datetime, timedelta, timezone

import pandas as pd

from tradebot.data.candles import fetch_candles, get_candles_cached, load_candles, save_candles


def _row(t):
    return {
        "candle_date_time_utc": t.strftime("%Y-%m-%dT%H:%M:%S"),
        "opening_price": 100.0, "high_price": 110.0, "low_price": 90.0, "trade_price": 105.0,
        "candle_acc_trade_volume": 1.0, "candle_acc_trade_price": 105.0,
    }


class FakeClient:
    """2023-01-01 부터 매일 캔들이 있는 가짜 API (최신순, to 미포함)."""

    def __init__(self, first=datetime(2023, 1, 1, tzinfo=timezone.utc), last=datetime(2024, 6, 30, tzinfo=timezone.utc)):
        self.first, self.last, self.calls = first, last, 0

    def get_candles(self, market, interval, count=200, to=None):
        self.calls += 1
        to_dt = datetime.strptime(to, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        rows, t = [], min(to_dt - timedelta(days=1), self.last)
        t = t.replace(hour=0, minute=0, second=0)
        while t >= self.first and len(rows) < count:
            if t < to_dt:
                rows.append(_row(t))
            t -= timedelta(days=1)
        return rows


def test_fetch_paginates_and_filters_range():
    c = FakeClient()
    df = fetch_candles(c, "KRW-BTC", "day", datetime(2023, 3, 1), datetime(2024, 3, 1),
                       now=datetime(2025, 1, 1, tzinfo=timezone.utc))
    assert df.index.min() == pd.Timestamp("2023-03-01", tz="UTC")
    assert df.index.max() == pd.Timestamp("2024-02-29", tz="UTC")
    assert len(df) == 366 and df.index.is_monotonic_increasing and not df.index.duplicated().any()
    assert c.calls >= 2


def test_drops_unclosed_candle():
    c = FakeClient()
    now = datetime(2024, 6, 30, 12, tzinfo=timezone.utc)  # 6/30 캔들은 아직 진행 중
    df = fetch_candles(c, "KRW-BTC", "day", datetime(2024, 6, 1), datetime(2024, 7, 1), now=now)
    assert df.index.max() == pd.Timestamp("2024-06-29", tz="UTC")


def test_csv_roundtrip(tmp_path):
    df = fetch_candles(FakeClient(), "KRW-BTC", "day", datetime(2024, 1, 1), datetime(2024, 2, 1),
                       now=datetime(2025, 1, 1, tzinfo=timezone.utc))
    save_candles(df, tmp_path / "x.csv")
    pd.testing.assert_frame_equal(load_candles(tmp_path / "x.csv"), df, check_freq=False)


def test_cache_reuses_local_data(tmp_path):
    c = FakeClient()
    a = get_candles_cached(c, "KRW-BTC", "day", datetime(2024, 1, 1), datetime(2024, 3, 1), tmp_path)
    calls = c.calls
    b = get_candles_cached(c, "KRW-BTC", "day", datetime(2024, 1, 10), datetime(2024, 2, 1), tmp_path)
    assert c.calls == calls  # 캐시 안의 구간은 API 호출 없음
    assert len(a) == 60 and len(b) == 22
    get_candles_cached(c, "KRW-BTC", "day", datetime(2023, 12, 1), datetime(2024, 3, 1), tmp_path)
    assert len(load_candles(tmp_path / "KRW-BTC_day.csv")) == 91
