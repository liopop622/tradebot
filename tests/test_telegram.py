from datetime import datetime, timezone

import pandas as pd
import requests

from tradebot import cli
from tradebot.backtest import CostModel, Criteria
from tradebot.bots.config import AppConfig
from tradebot.control import ControlState, handle_command, load_control, poll_commands, save_control
from tradebot.paper import PaperTrader, RunReport, daily_summary, status_text, summary_due
from tradebot.telegram import Telegram

from tests.test_paper import NO_COST, FakeClient, bot, days

UTC = timezone.utc
TOKEN = "123456:SECRET-TOKEN"


class FakeResp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class FakeSession:
    """텔레그램 API 흉내: getUpdates 는 준비한 메시지를, sendMessage 는 기록만."""

    def __init__(self, updates=None, fail=False):
        self.updates, self.fail, self.sent, self.offsets = list(updates or []), fail, [], []

    def post(self, url, json, timeout):
        if self.fail:
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
        if url.endswith("/getUpdates"):
            self.offsets.append(json.get("offset"))
            off = json.get("offset") or 0
            return FakeResp({"ok": True, "result": [u for u in self.updates if u["update_id"] >= off]})
        self.sent.append((json["chat_id"], json["text"]))
        return FakeResp({"ok": True, "result": {}})


def msg(uid, chat, text):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}


NOW = datetime(2026, 1, 6, 0, 5, tzinfo=UTC)


def test_commands_change_control():
    c = ControlState()
    assert "정지했습니다" in handle_command("/stop", c, lambda _: "", NOW) and c.halted and not c.sell_all
    assert "전량" not in handle_command("/stop", c, lambda _: "", NOW).split("\n")[0]
    assert "모두 팝니다" in handle_command("/sellall@MyBot", c, lambda _: "", NOW) and c.sell_all
    assert "풀었습니다" in handle_command("/resume", c, lambda _: "", NOW)
    assert not c.halted and not c.sell_all
    assert handle_command("/status", c, lambda ctl: f"상태 {ctl.halted}", NOW) == "상태 False"
    assert "/stop" in handle_command("/start", c, lambda _: "", NOW)  # 텔레그램 첫 시작 버튼 = 도움말


def test_poll_tells_chat_id_when_not_configured(tmp_path):
    s = FakeSession([msg(10, 777, "/start")])
    poll_commands(Telegram(TOKEN, None, s), tmp_path, lambda _: "")
    assert s.sent[0][0] == 777 and "777" in s.sent[0][1]
    assert load_control(tmp_path).update_offset == 11


def test_poll_ignores_strangers_and_remembers_offset(tmp_path):
    s = FakeSession([msg(1, 999, "/stop"), msg(2, 777, "/stop")])
    tg = Telegram(TOKEN, "777", s)
    assert poll_commands(tg, tmp_path, lambda _: "") == 1
    assert load_control(tmp_path).halted
    assert [chat for chat, _ in s.sent] == ["777"]  # 모르는 사람(999)에게는 답하지 않음
    # 다음 확인 때는 이미 처리한 메시지를 다시 받지 않는다
    s.updates.append(msg(3, 777, "/resume"))
    assert poll_commands(tg, tmp_path, lambda _: "") == 1
    assert s.offsets == [None, 3] and not load_control(tmp_path).halted


def test_token_never_printed(capsys):
    tg = Telegram(TOKEN, "777", FakeSession(fail=True))
    assert tg.send(f"토큰 {TOKEN} 포함") is False
    assert TOKEN not in capsys.readouterr().out
    s = FakeSession()
    Telegram(TOKEN, "777", s).send(f"토큰 {TOKEN}")
    assert TOKEN not in s.sent[0][1]


def test_from_env_without_token_is_none(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert Telegram.from_env() is None


def test_halted_skips_buy(tmp_path):
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=121)
    r = PaperTrader(bot(), NO_COST, c, tmp_path).run_once(NOW, halted=True)
    assert "정지 중: 매수 신호 무시" in r.events and not any("매수 30,000" in e for e in r.events)


def test_sell_all_liquidates_and_stays_out(tmp_path):
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=100)
    pt = PaperTrader(bot(), NO_COST, c, tmp_path)
    pt.run_once(NOW)  # 100 에 매수
    c.price = 110
    r = pt.run_once(datetime(2026, 1, 6, 1, 5, tzinfo=UTC), sell_all=True)
    assert any("kill_switch" in e for e in r.events)
    assert pd.read_csv(tmp_path / "trades.csv")["pnl"].iloc[0] == 3_000
    # 다음 날 매수 신호가 나와도 정지 중이라 사지 않는다
    c.daily = days([100, 100, 100, 110, 120, 130])
    r = pt.run_once(datetime(2026, 1, 7, 0, 5, tzinfo=UTC), sell_all=True)
    assert "정지 중: 매수 신호 무시" in r.events


def test_status_text(tmp_path):
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=100)
    PaperTrader(bot(), NO_COST, c, tmp_path).run_once(NOW)
    text = status_text(tmp_path, {"KRW-ETH": 110}, {"T": "KRW-ETH"}, "실행 중")
    assert "103,000원" in text and "+3.00%" in text and "보유 중" in text


class Boom:
    def get_ticker(self, market):
        raise RuntimeError("업비트 점검")


def test_paper_run_sends_trades_errors_and_daily_summary(tmp_path, monkeypatch):
    s = FakeSession()
    monkeypatch.setattr(Telegram, "from_env", classmethod(lambda cls: Telegram(TOKEN, "777", s)))
    cfg = AppConfig(mode="paper", cost=CostModel(0, 0), criteria=Criteria(), bots=[bot()])
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=121)
    assert cli._paper_run(cfg, tmp_path, client=c, now=NOW) == 0  # 한국시간 09:05
    texts = [t for _, t in s.sent]
    assert any("🔔 [T]" in t and "매수 30,000원" in t for t in texts)
    assert any("하루 요약" in t for t in texts)
    assert not summary_due(tmp_path, NOW)
    # 같은 날 다음 실행: 요약 다시 안 보냄. 오류는 알리고 실패 코드
    s.sent.clear()
    assert cli._paper_run(cfg, tmp_path, client=Boom(), now=NOW.replace(hour=1)) == 1
    assert len(s.sent) == 1 and "오류 [T]" in s.sent[0][1] and "업비트 점검" in s.sent[0][1]


def test_paper_run_reads_stop_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(Telegram, "from_env", classmethod(lambda cls: None))
    save_control(tmp_path, ControlState(halted=True))
    cfg = AppConfig(mode="paper", cost=CostModel(0, 0), criteria=Criteria(), bots=[bot()])
    c = FakeClient(days([100, 100, 100, 110, 120]), {}, price=121)
    assert cli._paper_run(cfg, tmp_path, client=c, now=NOW) == 0
    import json
    assert json.loads((tmp_path / "T.state.json").read_text(encoding="utf-8"))["qty"] == 0  # 매수 안 함


def test_stop_after_sellall_cancels_the_sale():
    c = ControlState()
    handle_command("/sellall", c, lambda _: "", NOW)
    reply = handle_command("/stop", c, lambda _: "", NOW)
    assert c.halted and not c.sell_all and "취소" in reply


def test_daily_summary_reads_mixed_time_formats(tmp_path):
    # 손절 체결 시각(정시)에는 소수점 초가 없고, 신호 체결 시각에는 있다
    (tmp_path / "trades.csv").write_text(
        "bot,exit_time,pnl\n"
        "T,2026-12-20T05:06:20.248827+00:00,-957.3\n"
        "T,2026-12-23T00:00:00+00:00,2511.74\n", encoding="utf-8")
    now = datetime(2026, 12, 23, 2, 26, tzinfo=timezone.utc)
    text = daily_summary(tmp_path, [RunReport("T", 100.0, 101_554.44, 1.55)], now, "정상")
    assert "지난 24시간 매도 1회, 실현 손익 +2,512원" in text
