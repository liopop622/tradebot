import json
from datetime import datetime, timezone

from tradebot.dashboard import build_data, build_site

UTC = timezone.utc

CONFIG = """
mode: paper
bots:
  - name: A
    market: KRW-ETH
    interval: day
    budget: 100000
    strategy: {name: ma_cross, params: {short: 20, long: 60}}
    risk: {stop_loss_pct: 12, trailing_stop_pct: 10, position_pct: 30}
    expected: {annual_return_pct: 10, max_drawdown_pct: 20, profit_factor: 1.4, trades_per_year: 36.5}
  - name: B
    market: KRW-BTC
    budget: 50000
    strategy: {name: ma_cross, params: {short: 20, long: 60}}
"""


def state(**kw):
    base = {"bot": "A", "budget": 100000.0, "cash": 70000.0, "started": "2026-12-01T00:00:00+00:00",
            "qty": 0.015, "entry_price": 2000000.0, "entry_time": "2026-12-05T00:00:00+00:00", "cost": 30000.0,
            "peak": 2100000.0, "last_hour": "2026-12-11T00:00:00+00:00", "trades": 2}
    return {**base, **kw}


def setup(tmp_path):
    cfg = tmp_path / "paper.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")
    sd = tmp_path / "paper"
    sd.mkdir()
    (sd / "A.state.json").write_text(json.dumps(state()), encoding="utf-8")
    (sd / "equity.csv").write_text(
        "date,bot,price,cash,position_value,equity,return_pct\n"
        "2026-12-01,A,2000000,100000,0,100000,0\n"
        "2026-12-02,A,2000000,70000,33000,103000,3\n"
        "2026-12-03,A,2000000,70000,24720,94720,-5.28\n", encoding="utf-8")
    (sd / "trades.csv").write_text(
        "bot,entry_time,entry_price,exit_time,exit_price,qty,cost,proceeds,pnl,return_pct,fees,slippage_cost,reason\n"
        "A,2026-12-01T00:00:00+00:00,1,2026-12-02T00:00:00+00:00,1,1,30000,33000,3000,10,30,1,signal\n"
        "A,2026-12-02T00:00:00+00:00,1,2026-12-03T00:00:00+00:00,1,1,30000,29000,-1000,-3.3,30,1,trailing_stop\n",
        encoding="utf-8")
    (sd / "control.json").write_text(json.dumps({"halted": True}), encoding="utf-8")
    return cfg, sd


def test_build_data(tmp_path):
    cfg, sd = setup(tmp_path)
    d = build_data(cfg, sd, {"KRW-ETH": 2200000.0}, now=datetime(2026, 12, 11, tzinfo=UTC))
    assert d["control"]["halted"] and d["control"]["label"] == "정지됨"
    a, b = d["bots"]
    assert a["status"] == "보유 중"
    assert a["equity"] == 70000 + 0.015 * 2200000  # 현재가로 평가
    assert a["position"]["pnl_pct"] == 10.0
    assert a["stats"]["trades"] == 2 and a["stats"]["win_rate"] == 50.0
    assert a["stats"]["profit_factor"] == 3.0
    assert round(a["stats"]["max_drawdown_pct"], 2) == round((103000 - 94720) / 103000 * 100, 2)
    assert a["days"] == 10.0 and a["expected_pace"]["trades"] == 1.0
    assert 0 < a["expected_pace"]["return_pct"] < 0.3
    assert a["trades"][0]["reason"] == "trailing_stop"  # 최근 거래가 먼저
    assert len(a["curve"]) == 3
    json.dumps(d)  # numpy 값이 남아 있지 않아야 함
    # 아직 기록이 없는 봇도 표시
    assert b["status"] == "기록 없음" and b["equity"] == 50000 and b["trades"] == []


def test_build_site_without_records(tmp_path):
    cfg = tmp_path / "paper.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")

    class Broken:
        def get_ticker(self, markets):
            raise RuntimeError("blocked")

    out = tmp_path / "site"
    d = build_site(cfg, tmp_path / "none", out, client=Broken())
    assert (out / "index.html").exists()
    saved = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert saved["control"]["label"] == "실행 중" and len(saved["bots"]) == 2
    assert d["bots"][0]["price"] is None
