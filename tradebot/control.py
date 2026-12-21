"""비상 정지 스위치와 텔레그램 명령 처리.

정지 상태는 state_dir/control.json 파일 하나에 저장한다 (모의 거래는 paper-state 브랜치의 paper/control.json).
이 파일은 명령 처리(텔레그램 워크플로)만 쓰고, 모의 거래 실행은 읽기만 한다.
파일을 직접 고쳐도 같은 효과가 난다: {"halted": true} 면 정지.

- 정지(/stop): 새 매수를 하지 않는다. 이미 산 코인은 그대로 두고 손절·매도 신호는 계속 지킨다.
- 전량 매도 후 정지(/sellall): 정지하면서, 다음 실행 때 보유 코인을 현재가로 모두 판다.
  팔리기 전에 /stop 을 보내면 매도 예약만 취소되고 정지는 유지된다.
- 재개(/resume): 정지를 푼다.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from tradebot.telegram import Telegram

CONTROL_FILE = "control.json"

HELP = (
    "명령어\n"
    "/status  봇 상태와 평가 금액 보기\n"
    "/stop  모든 봇 정지 (새 매수 중단, 보유 코인은 손절 규칙대로 유지)\n"
    "/sellall  모든 봇 정지 + 보유 코인 전량 매도\n"
    "/resume  정지 해제\n"
    "/help  이 안내\n\n"
    "명령은 바로 처리되지 않습니다. 보통 1시간 안에 확인하고, 몇 시간 걸릴 때도 있습니다."
)


@dataclass
class ControlState:
    halted: bool = False
    sell_all: bool = False
    changed_at: str | None = None
    update_offset: int = 0  # 다음에 받을 텔레그램 메시지 번호


def load_control(state_dir: Path) -> ControlState:
    path = Path(state_dir) / CONTROL_FILE
    if not path.exists():
        return ControlState()
    data = json.loads(path.read_text(encoding="utf-8"))
    return ControlState(**{k: v for k, v in data.items() if k in ControlState.__dataclass_fields__})


def save_control(state_dir: Path, control: ControlState) -> None:
    path = Path(state_dir) / CONTROL_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(control), ensure_ascii=False, indent=2), encoding="utf-8")


def control_label(c: ControlState) -> str:
    if c.halted and c.sell_all:
        return "정지됨 (전량 매도)"
    return "정지됨" if c.halted else "실행 중"


def handle_command(text: str, control: ControlState, status_fn: Callable[[ControlState], str], now: datetime) -> str:
    cmd = text.strip().split()[0].split("@")[0].lower() if text.strip() else ""
    stamp = now.astimezone(timezone.utc).isoformat()
    if cmd == "/stop":
        was, was_selling = control.halted, control.sell_all
        # 마지막 명령이 우선: /sellall 뒤의 /stop 은 전량 매도 예약을 취소한다
        control.halted, control.sell_all, control.changed_at = True, False, stamp
        if was_selling:
            head = "전량 매도 예약을 취소하고 정지만 유지합니다. (이미 팔린 코인은 되돌릴 수 없습니다)"
        else:
            head = "이미 정지 상태입니다." if was else "🛑 모든 봇을 정지했습니다."
        return head + (
            "\n다음 실행부터 새 매수를 하지 않습니다. 보유 코인은 손절 규칙대로 유지합니다.\n"
            "전부 팔려면 /sellall, 다시 시작하려면 /resume")
    if cmd == "/sellall":
        control.halted, control.sell_all, control.changed_at = True, True, stamp
        return ("🛑 모든 봇을 정지하고, 다음 실행(보통 1시간 안) 때 보유 코인을 현재가로 모두 팝니다.\n"
                "다시 시작하려면 /resume")
    if cmd == "/resume":
        if not control.halted:
            return "이미 실행 중입니다."
        control.halted, control.sell_all, control.changed_at = False, False, stamp
        return "▶️ 정지를 풀었습니다. 다음 실행부터 전략대로 매매합니다."
    if cmd == "/status":
        return status_fn(control)
    return HELP


def poll_commands(tg: Telegram, state_dir: Path, status_fn: Callable[[ControlState], str],
                  now: datetime | None = None) -> int:
    """새 텔레그램 메시지를 읽어 명령을 처리하고, 처리한 명령 수를 돌려준다.
    chat id 가 아직 설정되지 않았으면 메시지를 보낸 사람에게 그 대화의 chat id 를 알려 준다.
    설정된 chat id 가 아닌 곳에서 온 명령은 무시한다."""
    now = now or datetime.now(timezone.utc)
    control = load_control(state_dir)
    handled = 0
    for u in tg.get_updates(control.update_offset or None):
        control.update_offset = int(u["update_id"]) + 1
        msg = u.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        text = msg.get("text") or ""
        if chat is None:
            continue
        if tg.chat_id is None:
            tg.send(f"이 대화의 chat id 는 {chat} 입니다.\n"
                    "GitHub 저장소 Secrets 에 TELEGRAM_CHAT_ID 라는 이름으로 이 숫자를 넣어 주세요.", chat_id=chat)
            continue
        if str(chat) != tg.chat_id or not text.startswith("/"):
            continue
        tg.send(handle_command(text, control, status_fn, now))
        handled += 1
    save_control(state_dir, control)
    return handled
