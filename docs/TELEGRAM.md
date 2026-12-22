# 텔레그램 알림·비상 정지 설정

봇이 텔레그램으로 알려 주는 것
- 매매 체결 (매수, 매도, 손절, 돌파 매수 대기 등)
- 오류 (봇 실행 중 오류, 워크플로 실패)
- 하루 손익 요약 (매일 한국시간 오전 9시 17분쯤 실행 직후)

텔레그램에서 보낼 수 있는 명령
| 명령 | 하는 일 |
|---|---|
| `/status` | 봇 상태와 평가 금액 |
| `/stop` | 모든 봇 정지: 새 매수 중단, 이미 산 코인은 손절 규칙대로 유지 |
| `/sellall` | 모든 봇 정지 + 다음 실행(보통 1시간 안) 때 보유 코인 전량 매도. 팔리기 전에 `/stop` 을 보내면 매도만 취소 |
| `/resume` | 정지 해제 |
| `/help` | 명령어 안내 |

**명령은 바로 처리되지 않습니다.** 5분마다 확인하도록 예약해 두었지만 GitHub 예약 실행이 자주 빠져서, 실제 확인 간격은 보통 1시간이고
길 때는 3시간 45분이었습니다 (2026-12-18~21 실행 기록). 지금은 모의 거래라 괜찮지만, 실거래에는 상시 켜진 서버가 필요합니다.
정지 상태는 `paper-state` 브랜치의 `paper/control.json` 에 저장됩니다.

## 설정 방법 (한 번만)

**봇 토큰은 비밀번호와 같습니다. 채팅(Claude 포함)이나 코드에 붙여넣지 말고, GitHub Secrets 에만 넣으세요.**

### 1. 텔레그램 봇 만들기 (BotFather)
1. 텔레그램 앱에서 검색창에 `BotFather` 를 검색합니다. 이름 옆에 파란 체크 표시가 있는 공식 계정을 고릅니다.
2. `시작`(Start)을 누르고 `/newbot` 을 보냅니다.
3. 봇 이름을 물으면 아무 이름이나 보냅니다 (예: `규철 업비트 봇`).
4. 봇 아이디를 물으면 `bot` 으로 끝나는 영문 이름을 보냅니다 (예: `kc_upbit_alert_bot`). 이미 있으면 다른 이름으로.
5. BotFather 가 `Use this token to access the HTTP API:` 아래에 `123456789:AA...` 같은 긴 문자열을 줍니다. 이것이 **토큰**입니다. 복사만 해 두세요.

### 2. 토큰을 GitHub Secrets 에 넣기
1. https://github.com/liopop622/tradebot/settings/secrets/actions 에 들어갑니다 (저장소 → Settings → Secrets and variables → Actions).
2. `New repository secret` 을 누릅니다.
3. Name: `TELEGRAM_BOT_TOKEN`, Secret: 복사한 토큰 → `Add secret`.

### 3. chat id 알아내서 넣기
1. 텔레그램에서 방금 만든 봇 아이디를 검색해 들어가 `시작`(Start)을 누릅니다.
2. 다음 확인 때(보통 1시간 안) 봇이 `이 대화의 chat id 는 123456789 입니다` 라고 답합니다.
   (빨리 받으려면 저장소 Actions 탭 → telegram → Run workflow)
3. 2번과 같은 곳에서 `New repository secret` → Name: `TELEGRAM_CHAT_ID`, Secret: 그 숫자 → `Add secret`.
4. 봇에게 `/status` 를 보내 답장이 오면 끝입니다.

chat id 를 넣은 뒤에는 그 대화에서 온 명령만 받습니다. 다른 사람이 봇을 찾아 명령을 보내도 무시합니다.

## 토큰이 새었다면
BotFather 에게 `/revoke` 를 보내 봇을 고르면 옛 토큰이 바로 무효가 됩니다. 새 토큰을 Secrets 의 `TELEGRAM_BOT_TOKEN` 에 다시 넣으세요.

## 참고: GitHub 예약 실행
GitHub Actions 의 예약 실행(cron)은 정각·5분 단위처럼 붐비는 시각에 자주 밀리거나 빠집니다. 그래서 모의 거래는 매시 17분,
명령 확인은 3·8·13…분에 돌립니다. 그래도 한동안 안 돌면 Actions 탭에서 해당 워크플로를 골라 Run workflow 로 직접 실행할 수 있습니다.
