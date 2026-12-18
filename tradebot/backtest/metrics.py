"""성과 지표와 명세서 합격 조건 판정."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from tradebot.data.candles import INTERVAL_SECONDS

from .engine import BacktestResult

YEAR_SECONDS = 365 * 86400  # 코인은 365일 24시간 거래


def compute_metrics(res: BacktestResult) -> dict[str, float]:
    eq = res.equity
    final = float(eq.iloc[-1])
    bars_per_year = YEAR_SECONDS / INTERVAL_SECONDS[res.interval]
    years = len(eq) / bars_per_year

    rets = [t.return_pct for t in res.trades]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    n = len(rets)
    win_rate = len(wins) / n if n else 0.0
    avg_win = float(np.mean(wins)) if wins else 0.0
    avg_loss = -float(np.mean(losses)) if losses else 0.0  # 양수로 표시
    gross_profit = sum(t.pnl for t in res.trades if t.pnl > 0)
    gross_loss = -sum(t.pnl for t in res.trades if t.pnl <= 0)

    # 첫 캔들부터 손실이 나도 MDD에 들어가도록 초기 자금을 최고점의 시작값으로 둔다
    peak = eq.cummax().clip(lower=res.initial_capital)
    mdd = float(((peak - eq) / peak).max() * 100)

    bar_rets = eq.pct_change().dropna()
    std = float(bar_rets.std())
    sharpe = float(bar_rets.mean() / std * math.sqrt(bars_per_year)) if std > 0 else 0.0

    prices = res.prices
    return {
        "total_return_pct": (final / res.initial_capital - 1) * 100,
        "cagr_pct": ((final / res.initial_capital) ** (1 / years) - 1) * 100 if years > 0 and final > 0 else 0.0,
        "mdd_pct": mdd,
        "trades": n,
        "win_rate_pct": win_rate * 100,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        # 기대값 = 승률 × 평균 이익 − 패율 × 평균 손실 (거래당 %, 비용 차감 후)
        "expectancy_pct": win_rate * avg_win - (1 - win_rate) * avg_loss,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else (math.inf if gross_profit > 0 else 0.0),
        "sharpe": sharpe,
        "buy_hold_return_pct": (float(prices.iloc[-1]) / float(prices.iloc[0]) - 1) * 100,
        "final_equity": final,
        "total_fees": sum(t.fees for t in res.trades),
        "total_slippage": sum(t.slippage_cost for t in res.trades),
    }


@dataclass(frozen=True)
class Criteria:
    """명세서 F4 합격 조건 (기본값)."""

    min_expectancy_pct: float = 0.0  # 초과해야 함
    min_profit_factor: float = 1.3
    max_mdd_pct: float = 20.0
    min_trades: int = 30
    stability_pct: float = 20.0  # 파라미터 ±20%


def evaluate(metrics: dict[str, float], criteria: Criteria = Criteria()) -> dict[str, bool]:
    return {
        "기대값 > 0": metrics["expectancy_pct"] > criteria.min_expectancy_pct,
        f"PF ≥ {criteria.min_profit_factor}": metrics["profit_factor"] >= criteria.min_profit_factor,
        f"MDD ≤ {criteria.max_mdd_pct:g}%": metrics["mdd_pct"] <= criteria.max_mdd_pct,
        f"거래 ≥ {criteria.min_trades}회": metrics["trades"] >= criteria.min_trades,
    }
