"""봇 설정 (YAML).

봇 하나 = 전략 1개 + 코인 1개 + 예산 + 리스크 규칙.
봇마다 현금과 포지션을 따로 관리하므로 봇 A의 손실이 봇 B의 예산에 영향을 주지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tradebot.backtest import CostModel, Criteria, RiskRules
from tradebot.data.candles import INTERVAL_SECONDS
from tradebot.strategies import create_strategy


@dataclass(frozen=True)
class BotConfig:
    name: str
    market: str
    interval: str
    budget: float
    strategy: str
    params: dict[str, Any] = field(default_factory=dict)
    risk: RiskRules = RiskRules()
    walk_forward: dict[str, Any] | None = None
    enabled: bool = True

    def build_strategy(self):
        return create_strategy(self.strategy, self.params)


@dataclass(frozen=True)
class AppConfig:
    mode: str
    cost: CostModel
    criteria: Criteria
    bots: list[BotConfig]

    def bot(self, name: str) -> BotConfig:
        for b in self.bots:
            if b.name == name:
                return b
        raise KeyError(f"봇 없음: {name}")


def load_config(path: str | Path) -> AppConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return parse_config(raw)


def parse_config(raw: dict[str, Any]) -> AppConfig:
    mode = raw.get("mode", "paper")
    if mode not in ("paper", "live"):
        raise ValueError("mode 는 paper 또는 live 여야 합니다.")
    cost = CostModel(**raw.get("cost", {}))
    criteria = Criteria(**raw.get("criteria", {}))
    bots: list[BotConfig] = []
    names: set[str] = set()
    for b in raw.get("bots", []):
        strategy = b.get("strategy", {})
        bot = BotConfig(
            name=str(b["name"]),
            market=b["market"],
            interval=b.get("interval", "day"),
            budget=float(b["budget"]),
            strategy=strategy["name"],
            params=dict(strategy.get("params") or {}),
            risk=RiskRules(**(b.get("risk") or {})),
            walk_forward=b.get("walk_forward"),
            enabled=bool(b.get("enabled", True)),
        )
        if bot.name in names:
            raise ValueError(f"봇 이름 중복: {bot.name}")
        if bot.interval not in INTERVAL_SECONDS:
            raise ValueError(f"{bot.name}: 지원하지 않는 캔들 단위 {bot.interval}")
        if bot.budget < 5000:
            raise ValueError(f"{bot.name}: 예산은 업비트 최소 주문 금액 5,000원 이상이어야 합니다.")
        bot.build_strategy()  # 전략 이름·파라미터 검증
        names.add(bot.name)
        bots.append(bot)
    return AppConfig(mode, cost, criteria, bots)
