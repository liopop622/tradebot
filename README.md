# tradebot

업비트 자동거래 봇. 명세서는 [docs/SPEC.md](docs/SPEC.md).

현재 들어 있는 것: 업비트 시세·캔들 조회와 CSV 저장, 전략 플러그인 구조, 봇별 설정, 전략 3개(변동성 돌파·이동평균 교차·RSI)와 공통 하락장 필터(`trend_ma`), 백테스트 엔진과 합격 판정.
아직 없는 것: 주문 기능, 모의 거래(F3), 실시간 리스크 관리(F5), 거래 기록 DB(F6).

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
수수료 0.05%(매수·매도 양쪽)와 슬리피지 0.1%를 뺀 결과입니다.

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
config/bots.example.yaml  봇 6개 예시 (비트코인·이더리움 × 전략 3개)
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

## 개발 규칙

- `main` 은 검증된 코드만 들어가는 곳이고, 실거래는 `main` 이 아니라 버전 태그(예: `v0.1.0`)로만 배포합니다.
- 모든 PR은 GitHub Actions 에서 `pytest` 가 자동으로 돌고, 실패하면 병합하지 않습니다.
- 설정 기본값은 `mode: paper`(모의)입니다.

```bash
python -m pytest -q
```
