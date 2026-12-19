"""봇 전용 현황 페이지 (GitHub Pages).

모의 거래 기록(state_dir 의 *.state.json, trades.csv, equity.csv, control.json)과 봇 설정을 읽어
페이지가 쓰는 data.json 을 만들고, dashboard/index.html 과 함께 out_dir 에 저장한다.

- 읽기 전용: 주문 버튼이 없고, API 키를 쓰지 않는다. 현재가만 공개 시세 API로 조회한다(실패해도 계속).
- 저장소가 공개이므로 페이지도 누구나 볼 수 있다. 실돈 정보·키는 절대 넣지 않는다.
- 백테스트 기대치는 설정 파일의 봇별 `expected:` 항목에서 읽는다 (없으면 비교 칸을 비워 둠).
"""

from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from tradebot.control import control_label, load_control
from tradebot.paper import PaperState

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "dashboard"


def _read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path) if path.exists() and path.stat().st_size else pd.DataFrame()


def _num(v: Any, digits: int = 2) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, digits)


def _plain(v: Any) -> Any:
    """CSV 값(numpy 숫자, NaN)을 JSON 으로 저장할 수 있는 값으로."""
    if hasattr(v, "item"):
        v = v.item()
    return None if isinstance(v, float) and math.isnan(v) else v


def _max_drawdown(values: list[float]) -> float:
    peak, mdd = 0.0, 0.0
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100)
    return mdd


def _expected_pace(expected: dict, days: float) -> dict:
    """백테스트 기대치를 지금까지 지난 기간만큼으로 환산한다."""
    out: dict[str, float | None] = {}
    annual = expected.get("annual_return_pct")
    if annual is not None:
        out["return_pct"] = _num(((1 + annual / 100) ** (days / 365) - 1) * 100)
    per_year = expected.get("trades_per_year")
    if per_year is not None:
        out["trades"] = _num(per_year * days / 365, 1)
    return out


def build_data(config_path: Path, state_dir: Path, prices: dict[str, float] | None = None,
               now: datetime | None = None) -> dict:
    """페이지에 보여 줄 데이터. prices: 코인 -> 현재가 (없으면 마지막 잔고 기록의 가격 사용)."""
    now = now or datetime.now(timezone.utc)
    state_dir, prices = Path(state_dir), prices or {}
    raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
    bot_cfg = {str(b["name"]): b for b in raw.get("bots", [])}
    trades = _read_csv(state_dir / "trades.csv")
    equity = _read_csv(state_dir / "equity.csv")
    control = load_control(state_dir)

    states = {}
    for p in sorted(state_dir.glob("*.state.json")):
        s = PaperState(**json.loads(p.read_text(encoding="utf-8")))
        states[s.bot] = s

    bots = []
    for name in list(bot_cfg) + [n for n in states if n not in bot_cfg]:
        cfg = bot_cfg.get(name, {})
        s = states.get(name)
        market = cfg.get("market", "")
        eq_rows = equity[equity["bot"] == name] if not equity.empty else equity
        tr_rows = trades[trades["bot"] == name] if not trades.empty else trades
        curve = [{"date": r["date"], "equity": _num(r["equity"]), "price": _num(r["price"])}
                 for _, r in eq_rows.iterrows()]

        price = prices.get(market)
        if price is None and curve:
            price = curve[-1]["price"]
        budget = float(s.budget if s else cfg.get("budget", 0) or 0)
        if s is not None:
            mark = price if price is not None else s.entry_price
            equity_now = s.cash + s.qty * (mark or 0)
        else:
            equity_now = budget
        values = [c["equity"] for c in curve if c["equity"] is not None] + [equity_now]

        wins = tr_rows[tr_rows["pnl"] > 0] if len(tr_rows) else tr_rows
        losses = tr_rows[tr_rows["pnl"] <= 0] if len(tr_rows) else tr_rows
        loss_sum = float(-losses["pnl"].sum()) if len(losses) else 0.0
        pf = (float(wins["pnl"].sum()) / loss_sum) if loss_sum > 0 else None

        started = pd.Timestamp(s.started) if s else None
        days = max((pd.Timestamp(now) - started).total_seconds() / 86400, 0) if started is not None else 0
        expected = cfg.get("expected") or {}

        loss_label = s.loss_label(now) if s is not None else None
        if s is None:
            status = "기록 없음"
        elif loss_label:
            status = loss_label
        elif s.in_position:
            status = "보유 중"
        elif s.pending_buy:
            status = "돌파 매수 대기"
        else:
            status = "대기 (보유 없음)"

        strategy = cfg.get("strategy") or {}
        bots.append({
            "name": name,
            "market": market,
            "interval": cfg.get("interval", "day"),
            "strategy": strategy.get("name"),
            "params": strategy.get("params") or {},
            "risk": cfg.get("risk") or {},
            "enabled": bool(cfg.get("enabled", True)) and name in bot_cfg,
            "budget": _num(budget, 0),
            "started": s.started if s else None,
            "days": _num(days, 1),
            "price": _num(price),
            "equity": _num(equity_now, 0),
            "return_pct": _num((equity_now / budget - 1) * 100) if budget else None,
            "cash": _num(s.cash, 0) if s else None,
            "status": status,
            "position": {
                "qty": s.qty, "entry_price": _num(s.entry_price), "entry_time": s.entry_time,
                "cost": _num(s.cost, 0), "peak": _num(s.peak),
                "pnl_pct": _num((price / s.entry_price - 1) * 100) if price and s.entry_price else None,
            } if s and s.in_position else None,
            "pending_buy": _num(s.pending_buy) if s else None,
            "last_checked": s.last_hour if s else None,
            "stats": {
                "trades": int(len(tr_rows)),
                "wins": int(len(wins)),
                "win_rate": _num(len(wins) / len(tr_rows) * 100, 1) if len(tr_rows) else None,
                "profit_factor": _num(pf),
                "realized_pnl": _num(tr_rows["pnl"].sum(), 0) if len(tr_rows) else 0,
                "fees": _num(tr_rows["fees"].sum(), 0) if len(tr_rows) else 0,
                "max_drawdown_pct": _num(_max_drawdown(values)),
            },
            "expected": expected,
            "expected_pace": _expected_pace(expected, days),
            "curve": curve,
            "trades": [{k: _plain(v) for k, v in r.items() if k != "bot"}
                       for r in tr_rows.iloc[::-1].to_dict("records")],
        })

    return {
        "generated_at": now.astimezone(timezone.utc).isoformat(),
        "mode": raw.get("mode", "paper"),
        "control": {"label": control_label(control), "halted": control.halted,
                    "sell_all": control.sell_all, "changed_at": control.changed_at},
        "bots": bots,
    }


def build_site(config_path: Path, state_dir: Path, out_dir: Path, client=None,
               now: datetime | None = None) -> dict:
    """out_dir 에 index.html 과 data.json 을 만든다. client 가 있으면 현재가를 조회한다."""
    raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
    markets = sorted({b["market"] for b in raw.get("bots", []) if b.get("market")})
    prices: dict[str, float] = {}
    if client is not None and markets:
        try:
            for row in client.get_ticker(markets):
                prices[row["market"]] = float(row["trade_price"])
        except Exception as e:  # noqa: BLE001 - 현재가가 없어도 페이지는 만든다
            print(f"현재가 조회 실패 ({type(e).__name__}): 마지막 기록 가격 사용")
    data = build_data(config_path, state_dir, prices, now)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(TEMPLATE_DIR / "index.html", out_dir / "index.html")
    (out_dir / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    return data
