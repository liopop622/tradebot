"""명령줄 실행.

    python -m tradebot ticker KRW-BTC KRW-ETH
    python -m tradebot fetch --market KRW-BTC --interval day --start 2021-01-01
    python -m tradebot backtest --config config/bots.yaml --start 2021-01-01 [--bot A] [--validate]
    python -m tradebot backtest --csv data/candles/KRW-BTC_day.csv --strategy volatility_breakout --param k=0.5
    python -m tradebot paper run --config config/paper.yaml --state-dir state/paper
    python -m tradebot paper compare --config config/paper.yaml --state-dir state/paper
    python -m tradebot telegram poll --config config/paper.yaml --state-dir state/paper
    python -m tradebot notify "보낼 문장"
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import traceback
from datetime import datetime
from pathlib import Path

import pandas as pd

from tradebot.backtest import (
    CostModel, Criteria, RiskRules, compute_metrics, evaluate, parameter_stability, run_backtest, walk_forward,
)
from tradebot.backtest.validation import max_warmup
from tradebot.bots import BotConfig, load_config
from tradebot.data.candles import DEFAULT_DATA_DIR, INTERVAL_SECONDS, csv_path, fetch_candles, get_candles_cached, load_candles, save_candles
from tradebot.strategies import registered_strategies
from tradebot.upbit import UpbitClient


# 백테스트가 정상 실행됐지만 합격 조건에 미달 (실행 오류인 1과 구분)
EXIT_FAILED_CRITERIA = 3


def _date(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _parse_value(v: str):
    for cast in (int, float):
        try:
            return cast(v)
        except ValueError:
            pass
    return v


def _parse_params(items: list[str]) -> dict:
    return {k: _parse_value(v) for k, v in (p.split("=", 1) for p in items)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tradebot")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("ticker", help="현재가 조회")
    t.add_argument("markets", nargs="+")

    f = sub.add_parser("fetch", help="캔들을 받아 CSV로 저장")
    f.add_argument("--market", required=True)
    f.add_argument("--interval", default="day")
    f.add_argument("--start", type=_date, required=True)
    f.add_argument("--end", type=_date)
    f.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)

    sl = sub.add_parser("slippage", help="호가창으로 예상 슬리피지 측정")
    sl.add_argument("markets", nargs="+")
    sl.add_argument("--amount", type=float, default=100_000, help="주문 금액 (원)")
    sl.add_argument("--samples", type=int, default=10)
    sl.add_argument("--every", type=float, default=3.0, help="측정 간격 (초)")

    pp = sub.add_parser("paper", help="모의 거래 (실제 주문 없음)")
    pp.add_argument("action", choices=["run", "summary", "compare"])
    pp.add_argument("--config", type=Path, default=Path("config/paper.yaml"))
    pp.add_argument("--state-dir", type=Path, default=Path("state/paper"))

    tg = sub.add_parser("telegram", help="텔레그램 명령 처리 (/stop, /status 등)")
    tg.add_argument("action", choices=["poll"])
    tg.add_argument("--config", type=Path, default=Path("config/paper.yaml"))
    tg.add_argument("--state-dir", type=Path, default=Path("state/paper"))

    db = sub.add_parser("dashboard", help="현황 페이지(data.json + index.html) 만들기")
    db.add_argument("--config", type=Path, default=Path("config/paper.yaml"))
    db.add_argument("--state-dir", type=Path, default=Path("state/paper"))
    db.add_argument("--out", type=Path, default=Path("site"))
    db.add_argument("--no-price", action="store_true", help="현재가 조회 안 함 (마지막 기록 가격 사용)")

    nt = sub.add_parser("notify", help="텔레그램으로 메시지 한 줄 보내기")
    nt.add_argument("text")

    b = sub.add_parser("backtest", help="백테스트 실행과 합격 판정")
    b.add_argument("--config", type=Path, help="봇 설정 YAML")
    b.add_argument("--bot", action="append", help="특정 봇만 (여러 번 지정 가능)")
    b.add_argument("--list-bots", action="store_true", help="켜진 봇 이름을 JSON 으로 출력하고 끝 (워크플로용)")
    b.add_argument("--start", type=_date)
    b.add_argument("--end", type=_date)
    b.add_argument("--validate", action="store_true", help="파라미터 안정성·워크포워드 검증도 실행")
    b.add_argument("--csv", type=Path, help="설정 없이 CSV 하나로 실행")
    b.add_argument("--strategy", default="volatility_breakout", choices=registered_strategies())
    b.add_argument("--param", action="append", default=[],
                   help="전략 파라미터 key=value. --config 와 함께 쓰면 선택한 모든 봇에 덮어씀 (예: trend_ma=120)")
    b.add_argument("--interval", help="캔들 단위 (예: day, minute60). --config 와 쓰면 모든 봇의 단위를 덮어씀")
    b.add_argument("--budget", type=float, default=1_000_000)
    b.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    b.add_argument("--trades", action="store_true", help="거래 내역 출력")
    b.add_argument("--fee-rate", type=float, help="수수료 덮어쓰기 (원인 분석용, 예: 0)")
    b.add_argument("--slippage", type=float, help="슬리피지 덮어쓰기 (원인 분석용, 예: 0)")
    b.add_argument("--no-risk", action="store_true", help="손절·익절 끄기 (원인 분석용)")
    b.add_argument("--stop-loss", type=float, help="손절 %% 덮어쓰기 (0 = 끔)")
    b.add_argument("--trailing-stop", type=float, help="추적 손절 %% 덮어쓰기 (0 = 끔)")
    b.add_argument("--position-pct", type=float, help="투자 비중 %% 덮어쓰기 (예: 50)")

    args = ap.parse_args(argv)

    if args.cmd == "ticker":
        for row in UpbitClient().get_ticker(args.markets):
            print(f"{row['market']}: {row['trade_price']:,.0f}원 ({row['signed_change_rate'] * 100:+.2f}%)")
        return 0

    if args.cmd == "dashboard":
        from tradebot.dashboard import build_site
        data = build_site(args.config, args.state_dir, args.out, None if args.no_price else UpbitClient())
        for bot in data["bots"]:
            print(f"{bot['name']}: {bot['status']}, 평가 금액 {bot['equity']:,.0f}원 ({bot['return_pct'] or 0:+.2f}%)")
        print(f"현황 페이지 생성: {args.out}/index.html")
        return 0

    if args.cmd == "slippage":
        from tradebot.data.slippage import measure
        res = measure(UpbitClient(), args.markets, args.amount, args.samples, args.every)
        print(f"주문 금액 {args.amount:,.0f}원, {args.samples}회 측정 (중간가격 대비, 스프레드 절반 포함)")
        for m, r in res.items():
            print(f"  {m}: 매수 평균 {r['buy_avg'] * 100:.4f}% (최대 {r['buy_max'] * 100:.4f}%), "
                  f"매도 평균 {r['sell_avg'] * 100:.4f}% (최대 {r['sell_max'] * 100:.4f}%)")
        return 0

    if args.cmd == "paper":
        from tradebot.paper import summarize
        code = 0
        if args.action == "compare":
            from tradebot.compare import compare_all
            text, ok = compare_all(load_config(args.config), args.state_dir, UpbitClient())
            print(text)
            return 0 if ok else EXIT_FAILED_CRITERIA
        if args.action == "run":
            cfg = load_config(args.config)
            if cfg.mode != "paper":
                ap.error("모의 거래는 mode: paper 설정에서만 실행합니다.")
            code = _paper_run(cfg, args.state_dir)
        print(summarize(args.state_dir))
        return code

    if args.cmd == "telegram":
        return _telegram_poll(args.config, args.state_dir)

    if args.cmd == "notify":
        from tradebot.telegram import Telegram
        tg = Telegram.from_env()
        if tg is None:
            print("TELEGRAM_BOT_TOKEN 이 없어 보내지 않음")
            return 0
        return 0 if tg.send(args.text) else 1

    if args.cmd == "fetch":
        df = fetch_candles(UpbitClient(), args.market, args.interval, args.start, args.end)
        path = csv_path(args.market, args.interval, args.data_dir)
        save_candles(df, path)
        print(f"{len(df)}개 캔들 저장: {path}")
        return 0

    # backtest
    if args.csv:
        bot = BotConfig("csv", args.csv.stem, args.interval or "day", args.budget, args.strategy, _parse_params(args.param))
        candles = load_candles(args.csv)
        if args.end:
            candles = candles[candles.index < pd.Timestamp(args.end, tz="UTC")]
        start = pd.Timestamp(args.start, tz="UTC") if args.start else None
        bot = _override_risk(bot, args)
        ok = _run_bot(bot, candles, _override_cost(CostModel(), args), Criteria(), args.validate, args.trades, start)
        return 0 if ok else EXIT_FAILED_CRITERIA

    if not args.config:
        ap.error("--config 또는 --csv 가 필요합니다.")
    if not args.start and not args.list_bots:
        ap.error("--start 가 필요합니다.")
    cfg = load_config(args.config)
    if args.list_bots:
        print(json.dumps([b.name for b in cfg.bots if b.enabled]))
        return 0
    bots = [cfg.bot(n) for n in args.bot] if args.bot else [b for b in cfg.bots if b.enabled]
    client = UpbitClient()
    all_ok = True
    start = pd.Timestamp(args.start, tz="UTC")
    for bot in bots:
        if args.param:
            bot = dataclasses.replace(bot, params={**bot.params, **_parse_params(args.param)})
        if args.interval and args.interval != bot.interval:
            bot = _with_interval(bot, args.interval)
        # 지표 계산용 워밍업 캔들을 시작일 전에 더 받아, 모든 봇이 같은 날짜부터 거래하게 한다
        step = pd.Timedelta(seconds=INTERVAL_SECONDS[bot.interval])
        warm = bot.build_strategy().warmup
        if args.validate:  # 안정성 시험·워크포워드 조합 중 가장 긴 워밍업만큼 받아 같은 기간으로 비교
            warm = max_warmup(bot.strategy, bot.params, pct=cfg.criteria.stability_pct,
                              grid=(bot.walk_forward or {}).get("grid"))
        fetch_from = (start - step * (warm + 2)).to_pydatetime()
        candles = get_candles_cached(client, bot.market, bot.interval, fetch_from, args.end, args.data_dir)
        all_ok &= _run_bot(_override_risk(bot, args), candles, _override_cost(cfg.cost, args), cfg.criteria,
                           args.validate, args.trades, start)
    return 0 if all_ok else EXIT_FAILED_CRITERIA


def _paper_run(cfg, state_dir: Path, client=None, now: datetime | None = None) -> int:
    """설정의 모든 봇을 한 번 돌리고, 체결·오류·하루 요약을 텔레그램으로 보낸다.
    봇 하나가 오류를 내도 나머지는 계속 돌리고, 끝에 실패(1)로 끝내 워크플로에 표시되게 한다."""
    from datetime import timezone
    from tradebot.control import control_label, load_control
    from tradebot.paper import PaperTrader, daily_summary, mark_summary_sent, summary_due
    from tradebot.telegram import Telegram, notify

    now = now or datetime.now(timezone.utc)
    control = load_control(state_dir)
    label = control_label(control)
    tg = Telegram.from_env()
    client = client or UpbitClient()
    if control.halted:
        print(f"비상 정지 중: {label} (새 매수 안 함)")
    reports, failed = [], False
    for bot in (b for b in cfg.bots if b.enabled):
        try:
            r = PaperTrader(bot, cfg.cost, client, state_dir).run_once(
                now, halted=control.halted, sell_all=control.sell_all)
        except Exception as e:  # noqa: BLE001 - 한 봇의 오류가 다른 봇을 막지 않게
            failed = True
            traceback.print_exc()
            notify(tg, f"⚠️ 모의 거래 오류 [{bot.name}]\n{type(e).__name__}: {str(e)[:500]}")
            continue
        reports.append(r)
        print(f"{r.bot}: 현재가 {r.price:,.0f}원, 평가 금액 {r.equity:,.0f}원 ({r.return_pct:+.2f}%)")
        for e in r.events:
            print(f"  - {e}")
        if r.events:
            notify(tg, f"🔔 [{r.bot}] {bot.market} (모의 거래)\n" + "\n".join(r.events)
                   + f"\n평가 금액 {r.equity:,.0f}원 ({r.return_pct:+.2f}%)")
    if reports and tg is not None and tg.chat_id and summary_due(state_dir, now):
        if tg.send(daily_summary(state_dir, reports, now, label)):
            mark_summary_sent(state_dir, now)
    return 1 if failed else 0


def _telegram_poll(config: Path, state_dir: Path, client=None) -> int:
    from tradebot.control import control_label, load_control, poll_commands
    from tradebot.paper import status_text
    from tradebot.telegram import Telegram

    tg = Telegram.from_env()
    if tg is None:
        print("TELEGRAM_BOT_TOKEN 이 없어 명령 확인을 건너뜀")
        return 0
    markets = {b.name: b.market for b in load_config(config).bots if b.enabled}

    def status(control) -> str:
        prices = {}
        try:
            for row in (client or UpbitClient()).get_ticker(sorted(set(markets.values()))):
                prices[row["market"]] = float(row["trade_price"])
        except Exception as e:  # noqa: BLE001 - 현재가가 없어도 상태는 보여 준다
            print(f"현재가 조회 실패 ({type(e).__name__})")
        return status_text(state_dir, prices, markets, control_label(control))

    n = poll_commands(tg, state_dir, status)
    print(f"처리한 명령 {n}개, 현재 상태: {control_label(load_control(state_dir))}")
    return 0


def _with_interval(bot: BotConfig, interval: str) -> BotConfig:
    """캔들 단위를 바꾼다. 워크포워드 구간 길이(캔들 수)는 같은 기간이 되도록 환산한다.
    전략 파라미터(이동평균 기간 등)는 캔들 개수 그대로 둔다."""
    wf = bot.walk_forward
    if wf:
        ratio = INTERVAL_SECONDS[bot.interval] / INTERVAL_SECONDS[interval]
        wf = {**wf, "train_bars": int(wf["train_bars"] * ratio), "test_bars": int(wf["test_bars"] * ratio)}
    return dataclasses.replace(bot, interval=interval, walk_forward=wf)


def _override_cost(cost: CostModel, args) -> CostModel:
    return CostModel(
        fee_rate=cost.fee_rate if args.fee_rate is None else args.fee_rate,
        slippage=cost.slippage if args.slippage is None else args.slippage,
    )


def _override_risk(bot: BotConfig, args) -> BotConfig:
    risk = RiskRules(position_pct=bot.risk.position_pct) if args.no_risk else bot.risk
    changes = {}
    if args.stop_loss is not None:
        changes["stop_loss_pct"] = args.stop_loss or None
    if args.trailing_stop is not None:
        changes["trailing_stop_pct"] = args.trailing_stop or None
    if args.position_pct is not None:
        changes["position_pct"] = args.position_pct
    return dataclasses.replace(bot, risk=dataclasses.replace(risk, **changes))


def _fmt(v: float) -> str:
    if isinstance(v, int):
        return f"{v:,}"
    return "∞" if math.isinf(v) else f"{v:,.2f}"


def _run_bot(bot: BotConfig, candles: pd.DataFrame, cost: CostModel, criteria: Criteria,
             validate: bool, show_trades: bool, start: pd.Timestamp | None = None) -> bool:
    res = run_backtest(candles, bot.build_strategy(), bot.budget, cost, bot.risk, interval=bot.interval, start=start)
    m = compute_metrics(res)
    checks = evaluate(m, criteria)

    print(f"\n=== 봇 {bot.name} | {bot.market} {bot.interval} | {bot.strategy} {json.dumps(res.params)} ===")
    print(f"기간: {res.equity.index[0]:%Y-%m-%d} ~ {res.equity.index[-1]:%Y-%m-%d} ({len(res.equity)}개 캔들)")
    print(f"비용: 수수료 {cost.fee_rate * 100:g}% · 슬리피지 {cost.slippage * 100:g}% | "
          f"손절 {bot.risk.stop_loss_pct or '-'}% · 추적손절 {bot.risk.trailing_stop_pct or '-'}% · "
          f"익절 {bot.risk.take_profit_pct or '-'}% · 투자비중 {bot.risk.position_pct:g}%")
    print(f"예산 {bot.budget:,.0f}원 → {m['final_equity']:,.0f}원")
    labels = [
        ("총 수익률", "total_return_pct", "%"), ("연환산 수익률", "cagr_pct", "%"), ("최대 낙폭(MDD)", "mdd_pct", "%"),
        ("거래 횟수", "trades", "회"), ("승률", "win_rate_pct", "%"), ("평균 이익", "avg_win_pct", "%"),
        ("평균 손실", "avg_loss_pct", "%"), ("기대값(거래당)", "expectancy_pct", "%"), ("Profit Factor", "profit_factor", ""),
        ("샤프 비율", "sharpe", ""), ("단순 보유 수익률", "buy_hold_return_pct", "%"),
    ]
    for label, key, unit in labels:
        print(f"  {label:<14} {_fmt(m[key])}{unit}")
    total_cost = m["total_fees"] + m["total_slippage"]
    print(f"  {'비용 총액':<14} {total_cost:,.0f}원 (수수료 {m['total_fees']:,.0f} + 슬리피지 {m['total_slippage']:,.0f}, "
          f"예산의 {total_cost / bot.budget * 100:.1f}%)")

    if validate:
        stab = parameter_stability(candles, bot.strategy, bot.params, bot.budget, cost, bot.risk,
                                   pct=criteria.stability_pct, interval=bot.interval, start=start)
        for r in stab["rows"]:
            print(f"  안정성 {r['param']}={r['value']:.4g}: 기대값 {r['expectancy_pct']:.3f}%, PF {_fmt(r['profit_factor'])}")
        checks[f"파라미터 ±{criteria.stability_pct:g}% 안정성"] = stab["passed"]
        if bot.walk_forward:
            wf_cfg = bot.walk_forward
            wf = walk_forward(candles, bot.strategy, wf_cfg.get("grid", {}), bot.budget, cost, bot.risk,
                              train_bars=int(wf_cfg["train_bars"]), test_bars=int(wf_cfg["test_bars"]),
                              base_params=bot.params, interval=bot.interval,
                              min_train_trades=int(wf_cfg.get("min_train_trades", 10)), start=start)
            print(f"  워크포워드: {len(wf['folds'])}개 구간, 검증 거래 {wf['trades']}회, "
                  f"기대값 {wf['expectancy_pct']:.3f}%, PF {_fmt(wf['profit_factor'])}")
            checks["워크포워드"] = wf["trades"] > 0 and wf["expectancy_pct"] > 0 and wf["profit_factor"] >= criteria.min_profit_factor
        else:
            print("  워크포워드: 설정 없음 (bots.yaml 의 walk_forward)")

    print("  합격 조건:")
    for name, ok in checks.items():
        print(f"    [{'통과' if ok else '미달'}] {name}")
    passed = all(checks.values())
    print(f"  판정: {'합격' if passed else '불합격'}" + ("" if validate else " (안정성·워크포워드는 --validate 로 확인)"))

    if show_trades:
        for tr in res.trades:
            print(f"    {tr.entry_time:%Y-%m-%d %H:%M} 매수 {tr.entry_price:,.0f} → {tr.exit_time:%Y-%m-%d %H:%M} "
                  f"매도 {tr.exit_price:,.0f} ({tr.exit_reason}) {tr.return_pct:+.2f}%")
    return passed
