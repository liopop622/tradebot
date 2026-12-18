"""텔레그램 알림과 명령.

- 알림: 매매 체결, 오류, 하루 손익 요약을 보낸다.
- 명령: /stop, /sellall, /resume, /status, /help 로 모든 봇을 멈추거나 상태를 본다.

토큰과 chat id 는 환경 변수(TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)에서만 읽는다.
GitHub Actions 에서는 저장소 Secrets 로 넣는다. 토큰은 절대 출력·기록하지 않는다
(요청 오류 메시지에 주소가 섞여 토큰이 새지 않도록 오류 내용 대신 종류만 출력).
토큰이 없으면 알림은 조용히 건너뛴다.
"""

from __future__ import annotations

import os

import requests

API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4000  # 텔레그램 한 메시지 한도는 4096자


class Telegram:
    def __init__(self, token: str, chat_id: str | int | None = None, session: requests.Session | None = None):
        self._token = token
        self.chat_id = str(chat_id) if chat_id not in (None, "") else None
        self._session = session or requests.Session()

    @classmethod
    def from_env(cls) -> "Telegram | None":
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            return None
        return cls(token, os.environ.get("TELEGRAM_CHAT_ID", "").strip() or None)

    def redact(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _call(self, method: str, payload: dict) -> dict | None:
        try:
            resp = self._session.post(API.format(token=self._token, method=method), json=payload, timeout=15)
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            print(f"텔레그램 {method} 실패 ({type(e).__name__})")
            return None
        if not data.get("ok"):
            print(f"텔레그램 {method} 거절: {self.redact(str(data.get('description', '')))}")
            return None
        return data

    def send(self, text: str, chat_id: str | int | None = None) -> bool:
        target = chat_id if chat_id is not None else self.chat_id
        if target is None:
            print("텔레그램 chat id 가 없어 알림을 보내지 않음 (TELEGRAM_CHAT_ID)")
            return False
        text = self.redact(text)
        if len(text) > MAX_LEN:
            text = text[:MAX_LEN] + "\n…(생략)"
        return self._call("sendMessage", {"chat_id": target, "text": text}) is not None

    def get_updates(self, offset: int | None) -> list[dict]:
        payload: dict = {"timeout": 0, "allowed_updates": ["message"]}
        if offset:
            payload["offset"] = offset
        data = self._call("getUpdates", payload)
        return data.get("result", []) if data else []


def notify(tg: Telegram | None, text: str) -> None:
    """설정이 있으면 보내고, 없으면 아무것도 안 한다."""
    if tg is not None:
        tg.send(text)
