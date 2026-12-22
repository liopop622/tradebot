# CLAUDE.md — 업비트 자동거래 봇 개발 안내

사용자(규철)는 개발 비전공자이고 한국어를 씁니다. 설명은 쉬운 말로 합니다.
기능 명세와 확정된 결정은 `docs/SPEC.md` (특히 §0). 값이 충돌하면 명세서가 우선입니다.

## 프로젝트 구조
- `tradebot/upbit/` 업비트 REST 클라이언트 (시세 조회만 구현, 주문·계정 조회는 아직 없음)
- `tradebot/data/` 캔들 수집·CSV 캐시, 호가창 슬리피지 측정
- `tradebot/strategies/` 전략 플러그인 (`@register`): ma_cross, rsi, volatility_breakout
- `tradebot/backtest/` 엔진, 지표·합격 판정, 파라미터 안정성·워크포워드 검증
- `tradebot/bots/config.py` 봇 설정(YAML), `tradebot/paper.py` 모의 거래, `tradebot/compare.py` 백테스트와 판단 비교, `tradebot/cli.py` 명령
- `tradebot/telegram.py` 텔레그램 알림, `tradebot/control.py` 비상 정지(`paper/control.json`)와 /stop 등 명령 처리 (docs/TELEGRAM.md)
- `tradebot/dashboard.py` + `dashboard/index.html` 읽기 전용 현황 페이지 (GitHub Pages, `pages` 워크플로가 모의 거래 뒤 갱신, 공개)
- `config/bots.example.yaml` 백테스트 비교용 봇, `config/paper.yaml` 모의 거래 설정
- `.github/workflows/` tests(PR 자동 테스트), backtest, paper(매시간 모의 거래), telegram(5분마다 명령 확인), pages(현황 페이지), compare(모의·백테스트 판단 비교), slippage
- `.claude/skills/` 참고용 외부 스킬 (코드가 import하지 않음)

## 테스트 실행
```bash
pip install -r requirements.txt
python -m pytest -q
```
이 클라우드 환경에서는 `api.upbit.com` 이 막혀 있습니다. 실제 시세가 필요한 백테스트·슬리피지 측정은 GitHub Actions
(`backtest`, `slippage` 워크플로)에서 돌립니다. 모의 거래 기록은 `paper-state` 브랜치에 쌓입니다 (직접 수정 금지).

## 병합 규칙
- 실돈과 무관한 변경(문서, 백테스트, 데이터 수집, 모의 거래, 테스트)은 `tests` 통과 후 Claude가 바로 병합합니다.
- 아래를 건드리는 변경은 병합 전에 사용자에게 "무엇이 바뀌고 돈에 어떤 영향이 있는지"를 쉬운 말로 설명하고 확인받습니다.
  - 실제 주문 코드
  - API 키 처리 (키는 `.env` 에만, 절대 커밋·로그 출력 금지)
  - 리스크 한도 (손절, 비중, 낙폭·일일 손실 한도)
  - 실거래 버전 배포
- 실거래는 `main` 이 아니라 모의 거래로 검증한 버전 태그로만 배포합니다. 설정 기본값은 `mode: paper`.

## 작업 방식
- 새 전략은 백테스트 합격 조건(SPEC F4) → 모의 3주(백테스트와 판단 비교, SPEC §0) → 소액 실거래 순서로만 올립니다.
- 모델 분담: 코딩은 Opus, 설계 검토는 Sonnet, 웹 조사는 Haiku.
