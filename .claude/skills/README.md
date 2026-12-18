# 참고용 트레이딩 스킬

Claude가 이 저장소에서 봇을 개발할 때 참고하는 스킬입니다. 봇 코드가 import하는 모듈이 아닙니다.

## 출처

[agiprolabs/claude-trading-skills](https://github.com/agiprolabs/claude-trading-skills) (MIT 라이선스, `LICENSE-agiprolabs.md` 참고)에서 아래 5개를 원본 그대로 가져왔습니다.

| 스킬 | 참고하는 명세서 항목 |
|---|---|
| `strategy-framework` | F2 매매 전략 (전략 정의 템플릿, 평가 기준) |
| `walk-forward-validation` | F4 백테스트 (과최적화 방지, 워크포워드 검증) |
| `risk-management` | F5 리스크 관리 (일일 손실 한도, 서킷 브레이커, MDD) |
| `position-sizing` | F5 1회 주문 한도 (고정 비율, 변동성 기반 크기) |
| `exit-strategies` | F5 손절·익절, 트레일링 스톱 |

## 이 저장소에서 쓸 때 주의할 점

- 원본은 솔라나 DEX·PumpFun 기준 내용이 많습니다. 업비트 현물(KRW 마켓) 봇에는 해당 없는 부분(유동성 풀, MEV, 본딩 커브, 지갑 추적 등)은 무시합니다.
- 값이 충돌하면 `docs/SPEC.md`가 우선입니다. 업비트 기준으로는 수수료 0.05%, 최소 주문 금액 5,000원을 씁니다.
- `scripts/`의 파이썬 파일은 계산 예제(`--demo`)이며 네트워크를 쓰지 않습니다. 필요하면 참고해서 `src` 쪽에 직접 구현합니다.
