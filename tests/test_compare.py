from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from tradebot.backtest import CostModel, Criteria
from tradebot.bots.config import AppConfig
from tradebot.compare import compare_all, compare_bot
from tradebot.paper import PaperTrader

from tests.test_paper import NO_COST, FakeClient, bot, days

UTC = timezone.utc
CLOSES = [100, 100, 100, 100, 100, 100, 100, 100, 110, 120, 90, 80, 80]  # 1/1~1/13, 상승 뒤 하락
START = datetime(2026, 1, 8, 0, 20, tzinfo=UTC)


def run_paper(tmp_path, b, n_days=6):
    c = FakeClient(days(CLOSES), {}, price=100)
    for i in range(n_days):
        now = START + timedelta(days=i)
        c.price = CLOSES[min(7 + i, len(CLOSES) - 1)]
        PaperTrader(b, NO_COST, c, tmp_path).run_once(now)
    return c, START + timedelta(days=n_days - 1, hours=1)


def test_same_decisions_including_buy_and_sell(tmp_path):
    c, now = run_paper(tmp_path, bot())
    held = pd.read_csv(tmp_path / "equity.csv")["position_value"] > 0
    assert held.any() and not held.all()  # 산 날과 안 산 날이 모두 있는 시험
    r = compare_bot(bot(), NO_COST, tmp_path, c, now)
    assert r.passed and r.matched == 5  # 끝나지 않은 마지막 날은 제외


def test_mismatch_and_missing_days_are_reported(tmp_path):
    c, now = run_paper(tmp_path, bot())
    path = tmp_path / "equity.csv"
    df = pd.read_csv(path)
    first = df.loc[0, "date"]
    df.loc[1, "position_value"] = 0.0 if df.loc[1, "position_value"] > 0 else 1.0
    changed = df.loc[1, "date"]
    df.drop(index=0).to_csv(path, index=False)
    r = compare_bot(bot(), NO_COST, tmp_path, c, now)
    assert not r.passed and r.missing == [first] and [m[0] for m in r.mismatched] == [changed]
    text, ok = compare_all(AppConfig("paper", CostModel(), Criteria(), [bot()]), tmp_path, c, now)
    assert not ok and "원인 확인 필요" in text and changed in text


def test_first_day_is_not_a_pass(tmp_path):
    c, _ = run_paper(tmp_path, bot(), n_days=1)
    text, ok = compare_all(AppConfig("paper", CostModel(), Criteria(), [bot()]), tmp_path, c, START)
    assert not ok and "아직 비교할 날 없음" in text
