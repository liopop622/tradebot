# tradebot

업비트 자동거래 봇. 명세서는 [docs/SPEC.md](docs/SPEC.md).

현재 들어 있는 것: 업비트 시세·캔들 조회와 CSV 저장, 전략 플러그인 구조, 봇별 설정, 전략 3개(변동성 돌파·이동평균 교차·RSI)와 공통 하락장 필터(`trend_ma`), 백테스트 엔진과 합격 판정.
모의 거래(GitHub Actions, 매시간)도 돌아가는 중이고, 텔레그램 알림과 비상 정지(`/stop`)가 있습니다 ([설정 방법](docs/TELEGRAM.md)).
손절·익절·손실 한도(F5)는 모의 거래에 적용되어 있습니다.
아직 없는 것: 실제 주문·계정 조회 기능, 실거래용 리스크 관리(1회 주문 한도, API 오류 연속 시 정지), 거래 기록 DB(F6).

## 현재 결정 사항 (2026-12-18)

- 첫 전략: ETH 일봉 이동평균 교차(20/60), 투자 비중 30%, 추적 손절 10%, 고정 손절 12%
- 비용 가정: 수수료 0.05% + 슬리피지 0.05% (실측 BTC 0.02%, ETH 0.03%)
- 운용 예정 금액: 약 10만 원
- 백테스트·모의 거래는 GitHub Actions에서 실행, 모의 거래 기록은 `paper-state` 브랜치
- 실거래는 버전 태그로만 배포하고, 고정 IP 서버가 필요합니다 (업비트 허용 IP 때문)
- 자세한 내용은 [docs/SPEC.md](docs/SPEC.md) §0

## 설치

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp config/bots.example.yaml config/bots.yaml
```

## 사용법

```bash
# 현재가
python -m tradebot ticker KRW-BTC KRW-ETH

# 과거 캔들 받아서 data/candles/ 에 저장
python -m tradebot fetch --market KRW-BTC --interval day --start 2021-01-01

# 설정의 모든 봇 백테스트 (캔들은 자동으로 받아 캐시) + 과최적화 검증
python -m tradebot backtest --config config/bots.yaml --start 2021-01-01 --validate

# 봇 하나만, 거래 내역까지
python -m tradebot backtest --config config/bots.yaml --start 2021-01-01 --bot BTC_MA --trades

# 모든 봇에 하락장 필터를 켜고 비교
python -m tradebot backtest --config config/bots.yaml --start 2021-01-01 --param trend_ma=120
```

결과에는 총·연환산 수익률, MDD, 승률, 기대값, Profit Factor, 샤프 비율, 단순 보유 대비 성과와
명세서의 합격 조건(기대값 > 0, PF ≥ 1.3, MDD ≤ 20%, 거래 30회 이상, 파라미터 ±20% 안정성, 워크포워드) 판정이 나옵니다.
수수료 0.05%(매수·매도 양쪽)와 슬리피지 0.05%를 뺀 결과입니다.

## 구조

```
tradebot/
  upbit/client.py         업비트 REST 클라이언트 (requests + PyJWT, 요청 제한·재시도)
  data/candles.py         캔들 수집, 진행 중 캔들 제외, CSV 캐시
  strategies/base.py      전략 공통 인터페이스 + 등록소
  strategies/volatility_breakout.py
  backtest/engine.py      체결·수수료·슬리피지·손절/익절
  backtest/metrics.py     지표와 합격 조건
  backtest/validation.py  파라미터 안정성, 워크포워드
  bots/config.py          봇 설정 (YAML)
  paper.py                모의 거래 (가상 잔고, 매시간 실행)
  compare.py              모의 거래와 백테스트의 날짜별 판단 비교
  telegram.py, control.py 텔레그램 알림, 명령, 비상 정지 스위치
  dashboard.py            현황 페이지 데이터(data.json) 만들기
dashboard/index.html      현황 페이지 (GitHub Pages)
  data/slippage.py        호가창으로 슬리피지 측정
  strategies/ma_cross.py, rsi_reversion.py   나머지 전략
config/bots.example.yaml  백테스트 비교용 봇 7개 (합격 1개 ETH_MA_SAFE + 불합격 6개)
config/paper.yaml         모의 거래 설정 (합격한 ETH_MA_SAFE + 작동 점검용 BTC_TEST_1H)
```

### 봇 여러 개 운용

봇 하나 = 전략 + 코인 + 예산 + 리스크 규칙. `config/bots.yaml` 에 봇을 추가하면 되고, 봇마다 현금·포지션을 따로 계산합니다.

### 새 전략 추가

1. `tradebot/strategies/` 에 파일을 만들고 `Strategy` 를 상속, `@register("이름")` 을 붙입니다.
2. `generate(ctx)` 에서 매수/매도 신호를 반환합니다. `ctx.history` 는 확정된 캔들뿐이라 미래 데이터를 볼 수 없습니다.
3. `tradebot/strategies/__init__.py` 에 import 를 추가하고, 봇 설정의 `strategy.name` 으로 지정합니다.

GitHub 에서 돌리기: Actions 탭 → backtest → Run workflow (PC 필요 없음).

## 모의 거래

`config/paper.yaml` 의 봇을 GitHub Actions(`paper` 워크플로)가 매시간 실제 시세로 돌립니다. 실제 주문은 없습니다.
기록은 `paper-state` 브랜치의 `paper/` 폴더(`trades.csv` 거래, `equity.csv` 하루 한 번 잔고, `*.state.json` 현재 상태)에 쌓입니다.

```bash
python -m tradebot paper run --config config/paper.yaml --state-dir state/paper   # 로컬에서 한 번 실행
python -m tradebot paper summary --state-dir state/paper
```

### 백테스트와 판단 비교 (모의 거래 합격 기준)

모의 거래가 백테스트와 같은 날 같은 판단(보유/미보유)을 했는지 비교합니다. 일봉 봇만 비교하고, 수익성을 확인하는 기능은 아닙니다.
GitHub Actions 탭 → compare → Run workflow 로 돌리거나, 로컬에서 실행합니다.

```bash
python -m tradebot paper compare --config config/paper.yaml --state-dir state/paper
```

### 텔레그램 알림·비상 정지

체결·오류·하루 요약을 텔레그램으로 받고, `/stop`·`/sellall`·`/resume`·`/status` 명령으로 모든 봇을 멈추거나 상태를 봅니다.
설정 방법은 [docs/TELEGRAM.md](docs/TELEGRAM.md). 토큰은 GitHub Secrets 에만 넣습니다.

### 현황 페이지

https://liopop622.github.io/tradebot/ 에서 봇별 평가 금액·수익률, 잔고 그래프(그냥 보유했을 때와 비교), 보유 상태,
거래 내역, 정지 여부, 백테스트 기대치와의 비교를 볼 수 있습니다. 휴대폰에서도 보기 좋게 만들었습니다.

- 읽기 전용입니다. 주문 버튼이 없고 API 키를 쓰지 않습니다.
- `pages` 워크플로가 모의 거래 실행이 끝날 때마다(매시간) `paper-state` 기록으로 페이지를 다시 만듭니다.
- 저장소가 공개라 **페이지도 주소를 아는 누구나 볼 수 있습니다** (모의 거래 금액·거래 내역). 검색 엔진에는 올리지 않도록 표시해 두었습니다.
- 백테스트 기대치는 `config/paper.yaml` 의 봇별 `expected:` 에서 읽습니다.
- 처음 한 번은 저장소 Settings → Pages → Source 를 "GitHub Actions" 로 지정해야 합니다.

```bash
python -m tradebot dashboard --config config/paper.yaml --state-dir state/paper --out site --no-price   # 로컬에서 만들기
```

## 개발 규칙

- `main` 은 검증된 코드만 들어가는 곳이고, 실거래는 `main` 이 아니라 버전 태그(예: `v0.1.0`)로만 배포합니다.
- 모든 PR은 GitHub Actions 에서 `pytest` 가 자동으로 돌고, 실패하면 병합하지 않습니다.
- 설정 기본값은 `mode: paper`(모의)입니다.

```bash
python -m pytest -q
```
