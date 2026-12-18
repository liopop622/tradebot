"""과최적화 점검: 파라미터 안정성(±20%)과 워크포워드 검증."""

from __future__ import annotations

import itertools
from typing import Any

import pandas as pd

from tradebot.strategies import create_strategy

from .engine import CostModel, RiskRules, Trade, run_backtest
from .metrics import compute_metrics


def _perturbable(params: dict[str, Any]) -> dict[str, Any]:
    """±20%로 흔들 수 있는 파라미터: 0이 아닌 실수, 또는 5 이상인 정수 (1, 2 같은 작은 정수는 제외)."""
    out = {}
    for k, v in params.items():
        if isinstance(v, bool):
            continue
        if isinstance(v, float) and v != 0:
            out[k] = v
        elif isinstance(v, int) and v >= 5:
            out[k] = v
    return out


def perturbations(params: dict[str, Any], pct: float) -> list[tuple[str, dict[str, Any]]]:
    """파라미터를 하나씩 -pct%, +pct% 바꾼 (바꾼 키, 조합) 목록. 반올림해 값이 그대로면 뺀다."""
    out = []
    for key, value in _perturbable(params).items():
        for sign in (-1, 1):
            new = value * (1 + sign * pct / 100)
            new = round(new) if isinstance(value, int) else new
            if new != value:
                out.append((key, {**params, key: new}))
    return out


def max_warmup(strategy_name: str, params: dict[str, Any], *, pct: float = 20.0,
               grid: dict[str, list[Any]] | None = None) -> int:
    """기본·안정성 시험·워크포워드 조합 중 가장 긴 워밍업 (데이터를 미리 받을 양 계산용)."""
    base = create_strategy(strategy_name, params).params
    cands = [base, *(p for _, p in perturbations(base, pct))]
    if grid:
        keys = list(grid)
        cands += [{**base, **dict(zip(keys, v))} for v in itertools.product(*grid.values())]
    return max(create_strategy(strategy_name, c).warmup for c in cands)


def parameter_stability(
    candles: pd.DataFrame,
    strategy_name: str,
    params: dict[str, Any],
    capital: float,
    cost: CostModel,
    risk: RiskRules,
    *,
    pct: float = 20.0,
    interval: str = "day",
    start: pd.Timestamp | None = None,
) -> dict[str, Any]:
    """주요 파라미터를 하나씩 -pct%, +pct% 바꿔 돌린 결과. passed = 모든 경우 기대값 > 0."""
    base = {**create_strategy(strategy_name, params).params}
    rows = []
    for key, p in perturbations(base, pct):
        res = run_backtest(candles, create_strategy(strategy_name, p), capital, cost, risk, interval=interval, start=start)
        m = compute_metrics(res)
        rows.append({"param": key, "value": p[key], "expectancy_pct": m["expectancy_pct"], "profit_factor": m["profit_factor"]})
    return {"rows": rows, "passed": bool(rows) and all(r["expectancy_pct"] > 0 for r in rows)}


def walk_forward(
    candles: pd.DataFrame,
    strategy_name: str,
    grid: dict[str, list[Any]],
    capital: float,
    cost: CostModel,
    risk: RiskRules,
    *,
    train_bars: int,
    test_bars: int,
    base_params: dict[str, Any] | None = None,
    interval: str = "day",
    min_train_trades: int = 10,
    start: pd.Timestamp | None = None,
) -> dict[str, Any]:
    """학습 구간에서 grid 중 기대값이 가장 높은 파라미터를 고르고, 바로 다음 검증 구간에서 평가.
    구간을 test_bars 만큼 앞으로 밀며 반복한다. 검증 구간 거래만 모아 지표를 계산한다."""
    base_params = base_params or {}
    keys = list(grid)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*grid.values())] or [{}]
    # 학습 구간마다 앞쪽에 지표 계산용 워밍업 캔들을 붙여, 학습 구간 전체가 평가되게 한다
    warm = max(create_strategy(strategy_name, {**base_params, **c}).warmup for c in combos)
    folds = []
    test_trades: list[Trade] = []
    # start 가 있으면 첫 학습 구간을 start 부터 시작 (그 이전 캔들은 워밍업으로만 사용)
    first = warm if start is None else max(warm, int(candles.index.searchsorted(pd.Timestamp(start))))
    pos = first + train_bars
    while pos + test_bars <= len(candles):
        train = candles.iloc[pos - train_bars - warm : pos]
        train_start = candles.index[pos - train_bars]
        best, best_score = None, float("-inf")
        for combo in combos:
            p = {**base_params, **combo}
            m = compute_metrics(run_backtest(train, create_strategy(strategy_name, p), capital, cost, risk,
                                             interval=interval, start=train_start))
            if m["trades"] < min_train_trades:
                continue
            if m["expectancy_pct"] > best_score:
                best, best_score = p, m["expectancy_pct"]
        if best is not None:
            # 검증 구간: 워밍업용으로 앞 데이터를 붙이되 거래는 검증 구간 시작부터
            window = candles.iloc[pos - train_bars - warm : pos + test_bars]
            res = run_backtest(window, create_strategy(strategy_name, best), capital, cost, risk,
                               interval=interval, start=candles.index[pos])
            m = compute_metrics(res)
            test_trades.extend(res.trades)
            folds.append({"test_start": candles.index[pos], "params": best,
                          "train_expectancy_pct": best_score, "test_expectancy_pct": m["expectancy_pct"],
                          "test_profit_factor": m["profit_factor"], "test_trades": m["trades"]})
        pos += test_bars

    rets = [t.return_pct for t in test_trades]
    wins = [r for r in rets if r > 0]
    losses = [-r for r in rets if r <= 0]
    n = len(rets)
    wr = len(wins) / n if n else 0.0
    expectancy = wr * (sum(wins) / len(wins) if wins else 0) - (1 - wr) * (sum(losses) / len(losses) if losses else 0)
    gp = sum(t.pnl for t in test_trades if t.pnl > 0)
    gl = -sum(t.pnl for t in test_trades if t.pnl <= 0)
    pf = gp / gl if gl > 0 else (float("inf") if gp > 0 else 0.0)
    return {"folds": folds, "trades": n, "expectancy_pct": expectancy, "profit_factor": pf}
