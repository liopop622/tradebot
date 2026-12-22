"""모의 거래와 백테스트의 판단 비교 (SPEC §0 모의 거래 합격 기준).

모의 거래를 시작한 날부터 같은 설정으로 백테스트를 돌려, 날마다 "매매 판단 직후 코인을 들고 있었는지"가
같은지 본다. 거래가 한 번도 없어도 '안 산다'는 판단까지 비교할 수 있다. 수익성을 확인하는 기능은 아니다.

- 모의 쪽 기록은 equity.csv (UTC 하루의 첫 실행, 일봉 판단 직후에 한 줄씩 남음)를 쓴다. 그래서 일봉 봇만 비교한다.
- 오늘 일봉은 아직 끝나지 않아 백테스트에 없으므로 어제까지 비교한다.
- 손절은 모의가 1시간봉, 백테스트가 일봉으로 확인하므로 다를 수 있다. 다른 날은 원인을 사람이 확인한다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from tradebot.backtest import CostModel, run_backtest
from tradebot.bots import AppConfig, BotConfig
from tradebot.data.candles import fetch_candles


@dataclass
class Comparison:
    bot: str
    matched: int
    mismatched: list[tuple[str, bool, bool]]  # (날짜, 모의 보유, 백테스트 보유)
    missing: list[str]  # 모의 기록이 없는 날짜

    @property
    def passed(self) -> bool:
        return self.matched > 0 and not self.mismatched and not self.missing


def compare_bot(bot: BotConfig, cost: CostModel, state_dir: Path, client, now: datetime | None = None) -> Comparison:
    if bot.interval != "day":
        raise ValueError(f"{bot.name}: 일봉 봇만 비교할 수 있습니다.")
    now = now or datetime.now(timezone.utc)
    state = json.loads((Path(state_dir) / f"{bot.name}.state.json").read_text(encoding="utf-8"))
    start = pd.Timestamp(state["started"]).tz_convert("UTC").floor("D")
    strategy = bot.build_strategy()
    candles = fetch_candles(client, bot.market, "day",
                            (start - timedelta(days=strategy.warmup + 5)).to_pydatetime(), now, now=now)
    if candles.empty or candles.index[-1] < start:
        return Comparison(bot.name, 0, [], [])  # 아직 하루가 끝나지 않음
    res = run_backtest(candles, strategy, state["budget"], cost, bot.risk, start=start)

    rows = pd.read_csv(Path(state_dir) / "equity.csv")
    rows = rows[rows["bot"] == bot.name]
    paper = dict(zip(rows["date"], rows["position_value"] > 0))
    matched, mismatched, missing = 0, [], []
    for t, held in res.held_at_open.items():
        day = t.date().isoformat()
        if day not in paper:
            missing.append(day)
        elif bool(paper[day]) == bool(held):
            matched += 1
        else:
            mismatched.append((day, bool(paper[day]), bool(held)))
    return Comparison(bot.name, matched, mismatched, missing)


def compare_all(cfg: AppConfig, state_dir: Path, client, now: datetime | None = None) -> tuple[str, bool]:
    """켜진 봇을 모두 비교한 결과 글과, 비교한 봇이 전부 일치했는지."""
    def label(held: bool) -> str:
        return "보유" if held else "미보유"

    lines, results = [], []
    for bot in (b for b in cfg.bots if b.enabled):
        if bot.interval != "day":
            lines.append(f"{bot.name}: 일봉 봇이 아니라 비교하지 않음")
            continue
        if not (Path(state_dir) / f"{bot.name}.state.json").exists():
            lines.append(f"{bot.name}: 모의 거래 기록 없음")
            continue
        c = compare_bot(bot, cfg.cost, state_dir, client, now)
        results.append(c)
        total = c.matched + len(c.mismatched) + len(c.missing)
        verdict = "모두 일치" if c.passed else ("아직 비교할 날 없음" if total == 0 else "원인 확인 필요")
        lines.append(f"{c.bot}: {total}일 중 {c.matched}일 일치 → {verdict}")
        lines += [f"  - {d}: 모의 {label(p)}, 백테스트 {label(b)}" for d, p, b in c.mismatched]
        lines += [f"  - {d}: 모의 기록 없음" for d in c.missing]
    return "\n".join(lines), bool(results) and all(c.passed for c in results)
