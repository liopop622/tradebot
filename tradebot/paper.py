"""모의 거래 (Paper Trading).

실제 시세로 전략을 돌리되 주문은 가상 잔고에서 처리한다. API 키를 쓰지 않으며 실제 주문은 절대 내지 않는다.
주기적으로(예: 매시간) run_once() 를 호출하는 구조이고, 상태·기록은 파일(state_dir)에 남긴다.

한 번 실행할 때 하는 일
1. 지난 실행 이후 끝난 1시간봉을 시간순으로 보며 손절·추적 손절·익절을 확인한다
   (진입 뒤에 시작된 캔들만 사용. 갭으로 넘어가면 그 캔들 시가에 체결).
2. 전략 캔들(예: 일봉)이 새로 시작됐으면 확정된 캔들로 전략을 돌려, 지금 현재가로 매수·매도한다.
3. 상태(state.json), 거래 기록(trades.csv), 하루 한 번 잔고 기록(equity.csv)을 저장한다.
   저장은 모두 맨 끝에 한다. 중간에 오류가 나면 아무것도 남기지 않고 다음 실행이 처음부터 다시 한다.
비상 정지 중(halted)에는 새 매수를 하지 않고, sell_all 이면 보유 코인을 현재가로 판다 (tradebot/control.py).
손실 한도 (봇 설정 risk, SPEC F5):
- 일일 손실 한도(daily_loss_pct): 한국시간 하루 동안 평가 금액이 예산의 N% 이상 줄면 그날은 새 매수를 하지 않는다.
  기준은 전날 마지막 실행 때의 평가 금액. 다음 날(한국시간 0시 이후) 자동으로 풀린다.
- 누적 손실 한도(max_loss_pct): 평가 금액이 시작 예산보다 N% 이상 줄면 그 봇은 더 이상 새로 사지 않는다.
  보유 코인은 바로 팔지 않고 손절·매도 신호대로 정리한다. 자동으로 풀리지 않는다 (점검 후 봇 상태를 새로 시작해야 함).
수수료와 슬리피지는 백테스트와 같은 방식으로 반영한다.
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from tradebot.backtest import CostModel
from tradebot.backtest.engine import MIN_ORDER_KRW
from tradebot.bots import BotConfig
from tradebot.data.candles import INTERVAL_SECONDS, fetch_candles
from tradebot.strategies import Action, BarContext

TRADE_FIELDS = ["bot", "entry_time", "entry_price", "exit_time", "exit_price", "qty", "cost", "proceeds",
                "pnl", "return_pct", "fees", "slippage_cost", "reason"]
EQUITY_FIELDS = ["date", "bot", "price", "cash", "position_value", "equity", "return_pct"]


@dataclass
class PaperState:
    bot: str
    budget: float
    cash: float
    started: str
    qty: float = 0.0
    entry_price: float = 0.0
    entry_time: str | None = None
    cost: float = 0.0  # 수수료 포함 투입 금액
    fees: float = 0.0
    slippage_cost: float = 0.0
    peak: float = 0.0
    last_hour: str | None = None  # 손절 확인을 마친 마지막 1시간봉 시작 시각
    last_bar: str | None = None  # 전략을 돌린 마지막 전략 캔들 시작 시각
    last_equity_date: str | None = None
    bars_held: int = 0
    trades: int = 0
    pending_buy: float | None = None  # 아직 닿지 않은 돌파 매수 목표가 (이번 전략 캔들 동안 유효)
    pending_until: str | None = None  # 목표가가 유효한 마지막 시각 (전략 캔들 끝)
    last_equity: float | None = None  # 마지막 실행 때 평가 금액
    day: str | None = None  # 일일 손실을 재는 날짜 (한국시간)
    day_start_equity: float | None = None  # 그날 시작 평가 금액 (전날 마지막 실행 기준)
    buy_blocked_day: str | None = None  # 일일 손실 한도로 새 매수를 멈춘 날짜 (한국시간)
    loss_stopped_at: str | None = None  # 누적 손실 한도로 완전 정지한 시각 (None 이면 정상)

    @property
    def in_position(self) -> bool:
        return self.qty > 0

    def loss_label(self, now: datetime) -> str | None:
        """손실 한도에 걸려 있으면 사람이 읽을 설명, 아니면 None."""
        if self.loss_stopped_at:
            return "누적 손실 한도로 정지 (새 매수 안 함)"
        if self.buy_blocked_day == _kst_day(now):
            return "일일 손실 한도로 오늘 새 매수 중단"
        return None


@dataclass
class RunReport:
    bot: str
    price: float
    equity: float
    return_pct: float
    events: list[str] = field(default_factory=list)


KST = timezone(timedelta(hours=9))


def _kst_day(t: datetime) -> str:
    return pd.Timestamp(t).tz_convert(KST).date().isoformat()


def _iso(t: datetime | pd.Timestamp) -> str:
    return pd.Timestamp(t).tz_convert("UTC").isoformat() if pd.Timestamp(t).tzinfo else pd.Timestamp(t, tz="UTC").isoformat()


def load_state(path: Path, bot: BotConfig, now: datetime) -> PaperState:
    if path.exists():
        return PaperState(**json.loads(path.read_text(encoding="utf-8")))
    return PaperState(bot=bot.name, budget=bot.budget, cash=bot.budget, started=_iso(now), last_hour=_iso(now))


def save_state(path: Path, state: PaperState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")  # 쓰다가 끊겨도 기존 상태 파일이 깨지지 않게
    tmp.write_text(json.dumps(asdict(state), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _append_csv(path: Path, fields: list[str], row: dict) -> None:
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow(row)


class PaperTrader:
    def __init__(self, bot: BotConfig, cost: CostModel, client, state_dir: Path):
        self.bot, self.cost, self.client = bot, cost, client
        self.state_dir = Path(state_dir)
        self.state_path = self.state_dir / f"{bot.name}.state.json"
        self.trades_path = self.state_dir / "trades.csv"
        self.equity_path = self.state_dir / "equity.csv"
        self._new_trades: list[dict] = []  # 이번 실행에서 끝난 거래 (실행 끝에 한꺼번에 저장)

    # ------------------------------------------------------------ 체결
    def _buy(self, s: PaperState, raw_price: float, when: datetime, report: RunReport,
             stops_from: datetime | None = None) -> None:
        """stops_from: 손절 확인을 시작할 시각 (캔들 중간 체결이면 그 캔들 다음부터)."""
        amount = s.cash * self.bot.risk.position_pct / 100
        if amount < MIN_ORDER_KRW:
            report.events.append(f"매수 건너뜀: 주문 금액 {amount:,.0f}원 < 최소 {MIN_ORDER_KRW:,.0f}원")
            return
        price = raw_price * (1 + self.cost.slippage)
        fee = amount * self.cost.fee_rate
        qty = (amount - fee) / price
        s.cash -= amount
        s.qty, s.entry_price, s.entry_time, s.cost = qty, price, _iso(stops_from or when), amount
        s.pending_buy = s.pending_until = None
        s.fees, s.slippage_cost, s.peak, s.bars_held = fee, qty * (price - raw_price), price, 0
        report.events.append(f"매수 {amount:,.0f}원 @ {price:,.0f}")

    def _sell(self, s: PaperState, raw_price: float, when: datetime, reason: str, report: RunReport) -> None:
        price = raw_price * (1 - self.cost.slippage)
        gross = s.qty * price
        fee = gross * self.cost.fee_rate
        proceeds = gross - fee
        pnl = proceeds - s.cost
        self._new_trades.append({
            "bot": s.bot, "entry_time": s.entry_time, "entry_price": round(s.entry_price, 2),
            "exit_time": _iso(when), "exit_price": round(price, 2), "qty": s.qty, "cost": round(s.cost, 2),
            "proceeds": round(proceeds, 2), "pnl": round(pnl, 2), "return_pct": round(pnl / s.cost * 100, 4),
            "fees": round(s.fees + fee, 2), "slippage_cost": round(s.slippage_cost + s.qty * (raw_price - price), 2),
            "reason": reason,
        })
        s.cash += proceeds
        s.qty, s.entry_price, s.entry_time, s.cost, s.fees, s.slippage_cost, s.peak, s.bars_held = (
            0.0, 0.0, None, 0.0, 0.0, 0.0, 0.0, 0)
        s.trades += 1
        report.events.append(f"매도({reason}) @ {price:,.0f}, 손익 {pnl:+,.0f}원")

    # ------------------------------------------------------------ 손절
    def _stop_level(self, s: PaperState) -> tuple[float | None, str]:
        risk = self.bot.risk
        stop = s.entry_price * (1 - risk.stop_loss_pct / 100) if risk.stop_loss_pct else None
        reason = "stop_loss"
        if risk.trailing_stop_pct:
            trail = s.peak * (1 - risk.trailing_stop_pct / 100)
            if stop is None or trail > stop:
                stop, reason = trail, "trailing_stop"
        return stop, reason

    def _check_stops(self, s: PaperState, now: datetime, report: RunReport, halted: bool = False) -> None:
        start = pd.Timestamp(s.last_hour) if s.last_hour else pd.Timestamp(now) - pd.Timedelta(hours=1)
        hours = fetch_candles(self.client, self.bot.market, "minute60", start.to_pydatetime(), now, now=now)
        hours = hours[hours.index > start] if s.last_hour else hours
        if halted and s.pending_buy is not None:
            s.pending_buy = s.pending_until = None
            report.events.append("정지 중: 돌파 매수 대기 취소")
        for t, row in hours.iterrows():
            s.last_hour = _iso(t)
            if not s.in_position and s.pending_buy is not None:
                if t >= pd.Timestamp(s.pending_until):
                    s.pending_buy = s.pending_until = None
                elif row["high"] >= s.pending_buy:
                    # 거래소에 걸어 둔 돌파 매수 주문이 이 캔들에서 체결된 것으로 처리
                    fill = max(s.pending_buy, row["open"])
                    report.events.append(f"돌파 매수 체결 ({t:%m-%d %H시} 캔들)")
                    self._buy(s, fill, t.to_pydatetime(), report, stops_from=(t + pd.Timedelta(hours=1)).to_pydatetime())
                continue
            if not s.in_position or t < pd.Timestamp(s.entry_time):
                continue  # 진입 전에 시작된 캔들은 진입 전 가격이 섞여 있으므로 쓰지 않음
            stop, reason = self._stop_level(s)
            take_pct = self.bot.risk.take_profit_pct
            take = s.entry_price * (1 + take_pct / 100) if take_pct else None
            if stop is not None and row["open"] <= stop:
                self._sell(s, row["open"], t.to_pydatetime(), reason, report)
            elif take is not None and row["open"] >= take:
                self._sell(s, row["open"], t.to_pydatetime(), "take_profit", report)
            elif stop is not None and row["low"] <= stop:  # 한 캔들에서 둘 다 닿으면 손절 우선 (백테스트와 같음)
                self._sell(s, stop, (t + pd.Timedelta(hours=1)).to_pydatetime(), reason, report)
            elif take is not None and row["high"] >= take:
                self._sell(s, take, (t + pd.Timedelta(hours=1)).to_pydatetime(), "take_profit", report)
            else:
                s.peak = max(s.peak, row["high"])

    # ------------------------------------------------------------ 전략
    def _run_strategy(self, s: PaperState, now: datetime, price: float, report: RunReport,
                      halted: bool = False) -> None:
        step = INTERVAL_SECONDS[self.bot.interval]
        strategy = self.bot.build_strategy()
        candles = fetch_candles(self.client, self.bot.market, self.bot.interval,
                                now - timedelta(seconds=step * (strategy.warmup + 5)), now, now=now)
        if len(candles) < strategy.warmup:
            report.events.append("캔들 부족으로 전략 건너뜀")
            return
        bar_start = candles.index[-1] + pd.Timedelta(seconds=step)  # 지금 진행 중인 전략 캔들
        if s.last_bar and pd.Timestamp(s.last_bar) >= bar_start:
            return  # 이번 캔들에서 이미 전략을 돌림
        # 진행 중인 캔들의 실제 시가 (없으면 현재가)
        latest = self.client.get_candles(self.bot.market, self.bot.interval, count=1,
                                         to=(now + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        bar_open = price
        if latest and pd.Timestamp(latest[0]["candle_date_time_utc"], tz="UTC") == bar_start:
            bar_open = float(latest[0]["opening_price"])
        if s.in_position:
            s.bars_held += 1
        s.pending_buy = s.pending_until = None
        ctx = BarContext(time=bar_start, open=bar_open, history=candles, in_position=s.in_position,
                         entry_price=s.entry_price or None, bars_held=s.bars_held)
        for sig in strategy.on_bar(ctx):
            if sig.action is Action.SELL and s.in_position:
                self._sell(s, price, now, sig.reason or "signal", report)
                if not halted:  # 매도 비용까지 반영해 손실 한도를 다시 확인 (같은 캔들의 재매수 방지)
                    halted = self._check_loss_limits(s, now, price, report)
            elif sig.action is Action.BUY and not s.in_position and halted:
                report.events.append("정지 중: 매수 신호 무시")
            elif sig.action is Action.BUY and not s.in_position:
                if sig.price is None or price >= sig.price:
                    self._buy(s, price, now, report)
                else:
                    s.pending_buy = float(sig.price)
                    s.pending_until = _iso(bar_start + pd.Timedelta(seconds=step))
                    report.events.append(f"돌파 매수 대기 (목표 {sig.price:,.0f}, 현재 {price:,.0f})")
        s.last_bar = _iso(bar_start)

    # ------------------------------------------------------------ 손실 한도
    def _check_loss_limits(self, s: PaperState, now: datetime, price: float, report: RunReport) -> bool:
        """누적·일일 손실 한도를 확인한다. 새 매수를 막아야 하면 True."""
        risk = self.bot.risk
        if s.loss_stopped_at:
            return True
        equity = s.cash + s.qty * price
        total_loss = s.budget - equity
        if risk.max_loss_pct and total_loss >= s.budget * risk.max_loss_pct / 100:
            s.pending_buy = s.pending_until = None
            s.loss_stopped_at = _iso(now)
            report.events.append(
                f"🚨 누적 손실 한도({risk.max_loss_pct:g}%) 도달: 손실 {total_loss:,.0f}원 "
                f"(시작 {s.budget:,.0f}원 → {equity:,.0f}원). 이 봇은 더 이상 새로 사지 않습니다. "
                + ("보유 코인은 손절·매도 신호대로 정리합니다. " if s.in_position else "")
                + "점검 후 다시 시작하기 전까지 정지 상태가 유지됩니다.")
            return True
        today = _kst_day(now)
        if s.buy_blocked_day == today:
            return True
        base = s.day_start_equity if s.day_start_equity is not None else equity
        day_loss = base - equity
        if risk.daily_loss_pct and day_loss >= s.budget * risk.daily_loss_pct / 100:
            s.buy_blocked_day = today
            if s.pending_buy is not None:
                s.pending_buy = s.pending_until = None
            report.events.append(
                f"⚠️ 일일 손실 한도({risk.daily_loss_pct:g}%) 도달: 오늘 손실 {day_loss:,.0f}원. "
                "오늘(한국시간)은 새로 사지 않습니다. 보유 코인은 손절 규칙대로 유지하고, 내일 자동으로 다시 시작합니다.")
            return True
        return False

    # ------------------------------------------------------------ 한 번 실행
    def run_once(self, now: datetime | None = None, halted: bool = False, sell_all: bool = False) -> RunReport:
        """halted: 비상 정지 (새 매수 안 함). sell_all: 정지 + 보유 코인 전량 매도."""
        now = now or datetime.now(timezone.utc)
        halted = halted or sell_all
        self._new_trades = []
        s = load_state(self.state_path, self.bot, now)
        price = float(self.client.get_ticker(self.bot.market)[0]["trade_price"])
        report = RunReport(self.bot.name, price, 0.0, 0.0)

        today = _kst_day(now)
        if s.day != today:  # 한국시간 새 날: 일일 손실 기준을 전날 마지막 평가 금액으로
            s.day = today
            s.day_start_equity = s.last_equity if s.last_equity is not None else s.cash + s.qty * price
        halted = halted or sell_all or s.buy_blocked_day == today or bool(s.loss_stopped_at)

        self._check_stops(s, now, report, halted)
        if sell_all and s.in_position:
            self._sell(s, price, now, "kill_switch", report)
        halted = self._check_loss_limits(s, now, price, report) or halted
        self._run_strategy(s, now, price, report, halted)

        equity = s.cash + s.qty * price
        s.last_equity = equity
        report.equity, report.return_pct = equity, (equity / s.budget - 1) * 100
        for trade in self._new_trades:
            _append_csv(self.trades_path, TRADE_FIELDS, trade)
        utc_day = now.astimezone(timezone.utc).date().isoformat()
        if s.last_equity_date != utc_day:
            _append_csv(self.equity_path, EQUITY_FIELDS, {
                "date": utc_day, "bot": s.bot, "price": price, "cash": round(s.cash, 2),
                "position_value": round(s.qty * price, 2), "equity": round(equity, 2),
                "return_pct": round(report.return_pct, 4)})
            s.last_equity_date = utc_day
        save_state(self.state_path, s)
        return report


def summarize(state_dir: Path) -> str:
    """모의 거래 누적 요약 (마크다운)."""
    state_dir = Path(state_dir)
    lines = ["| 봇 | 시작 | 평가 금액 | 수익률 | 거래 | 승률 | 보유 중 |", "|---|---|---|---|---|---|---|"]
    trades = pd.read_csv(state_dir / "trades.csv") if (state_dir / "trades.csv").exists() else pd.DataFrame()
    equity = pd.read_csv(state_dir / "equity.csv") if (state_dir / "equity.csv").exists() else pd.DataFrame()
    for path in sorted(state_dir.glob("*.state.json")):
        s = PaperState(**json.loads(path.read_text(encoding="utf-8")))
        eq = equity[equity["bot"] == s.bot]["equity"].iloc[-1] if not equity.empty and (equity["bot"] == s.bot).any() else s.cash
        t = trades[trades["bot"] == s.bot] if not trades.empty else trades
        wins = int((t["pnl"] > 0).sum()) if len(t) else 0
        lines.append(f"| {s.bot} | {s.started[:10]} | {eq:,.0f}원 | {(eq / s.budget - 1) * 100:+.2f}% | {len(t)}회 | "
                     f"{(wins / len(t) * 100 if len(t) else 0):.0f}% | {'예' if s.in_position else '아니오'} |")
    return "\n".join(lines)


def _load_states(state_dir: Path) -> list[PaperState]:
    return [PaperState(**json.loads(p.read_text(encoding="utf-8"))) for p in sorted(Path(state_dir).glob("*.state.json"))]


def status_text(state_dir: Path, prices: dict[str, float], markets: dict[str, str], control_label: str) -> str:
    """텔레그램 /status 답장. prices: 코인 -> 현재가, markets: 봇 이름 -> 코인."""
    lines = [f"📋 모의 거래 상태: {control_label}"]
    states = _load_states(state_dir)
    if not states:
        lines.append("아직 실행 기록이 없습니다.")
    for s in states:
        price = prices.get(markets.get(s.bot, ""))
        mark = price if price is not None else s.entry_price
        equity = s.cash + s.qty * mark
        lines.append(f"\n[{s.bot}] {markets.get(s.bot, '')}")
        lines.append(f"평가 금액 {equity:,.0f}원 ({(equity / s.budget - 1) * 100:+.2f}%, 시작 {s.budget:,.0f}원)")
        if s.in_position:
            pnl = (mark / s.entry_price - 1) * 100 if s.entry_price else 0.0
            lines.append(f"보유 중: 매수가 {s.entry_price:,.0f} → 현재 {mark:,.0f} ({pnl:+.2f}%)")
        elif s.pending_buy:
            lines.append(f"보유 없음, 돌파 매수 대기 {s.pending_buy:,.0f}")
        else:
            lines.append("보유 없음")
        lines.append(f"완료한 거래 {s.trades}회")
        if (label := s.loss_label(datetime.now(timezone.utc))):
            lines.append(f"🚫 {label}")
        if price is None:
            lines.append("(현재가 조회 실패: 매수가 기준으로 계산)")
    if states and states[0].last_hour:
        last = pd.Timestamp(max(s.last_hour for s in states if s.last_hour)).tz_convert(KST)
        lines.append(f"\n마지막 확인한 1시간봉: {last:%m-%d %H}시 (한국시간)")
    return "\n".join(lines)


def daily_summary(state_dir: Path, reports: list[RunReport], now: datetime, control_label: str) -> str:
    """하루 손익 요약 (텔레그램). 어제 잔고 기록 대비 변화와 지난 24시간 거래를 보여 준다."""
    state_dir = Path(state_dir)
    equity = pd.read_csv(state_dir / "equity.csv") if (state_dir / "equity.csv").exists() else pd.DataFrame()
    trades = pd.read_csv(state_dir / "trades.csv") if (state_dir / "trades.csv").exists() else pd.DataFrame()
    since = pd.Timestamp(now) - pd.Timedelta(days=1)
    lines = [f"📊 하루 요약 {now.astimezone(KST):%Y-%m-%d} (모의 거래, {control_label})"]
    total, total_budget = 0.0, 0.0
    states = {s.bot: s for s in _load_states(state_dir)}
    for r in reports:
        s = states.get(r.bot)
        budget = s.budget if s else r.equity
        total += r.equity
        total_budget += budget
        lines.append(f"\n[{r.bot}] 평가 {r.equity:,.0f}원 (누적 {r.return_pct:+.2f}%)")
        rows = equity[equity["bot"] == r.bot] if not equity.empty else equity
        if len(rows) >= 2:
            prev = float(rows["equity"].iloc[-2])
            lines.append(f"어제 대비 {r.equity - prev:+,.0f}원 ({(r.equity / prev - 1) * 100:+.2f}%)")
        t = trades[(trades["bot"] == r.bot) & (pd.to_datetime(trades["exit_time"], utc=True, format="ISO8601") > since)] \
            if not trades.empty else trades
        if len(t):
            lines.append(f"지난 24시간 매도 {len(t)}회, 실현 손익 {t['pnl'].sum():+,.0f}원")
        if s is not None:
            lines.append(f"보유 중 (매수가 {s.entry_price:,.0f})" if s.in_position else "보유 없음")
            if (label := s.loss_label(now)):
                lines.append(f"🚫 {label}")
    if len(reports) > 1 and total_budget:
        lines.append(f"\n전체 {total:,.0f}원 ({(total / total_budget - 1) * 100:+.2f}%)")
    return "\n".join(lines)


def summary_due(state_dir: Path, now: datetime, hour_kst: int = 9) -> bool:
    """오늘(한국시간) 요약을 아직 안 보냈고 hour_kst 시가 지났으면 True."""
    path = Path(state_dir) / "notify.json"
    last = json.loads(path.read_text(encoding="utf-8")).get("last_summary_date") if path.exists() else None
    local = now.astimezone(KST)
    return local.hour >= hour_kst and last != local.date().isoformat()


def mark_summary_sent(state_dir: Path, now: datetime) -> None:
    path = Path(state_dir) / "notify.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last_summary_date": now.astimezone(KST).date().isoformat()}), encoding="utf-8")
