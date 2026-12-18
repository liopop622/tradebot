"""전략 플러그인.

새 전략 추가 방법:
1. 이 폴더에 파일을 만들고 Strategy를 상속한 클래스를 작성한다.
2. 클래스에 @register("전략이름") 을 붙인다.
3. 아래 import 목록에 모듈을 추가한다.
4. config/bots.yaml 에서 strategy.name 으로 지정한다.
"""

from .base import Action, BarContext, Signal, Strategy, create_strategy, register, registered_strategies
from . import ma_cross, rsi_reversion, volatility_breakout  # noqa: F401  (등록용 import)

__all__ = ["Action", "BarContext", "Signal", "Strategy", "create_strategy", "register", "registered_strategies"]
