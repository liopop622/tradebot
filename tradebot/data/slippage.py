"""호가창으로 예상 슬리피지 측정.

슬리피지 = 주문을 호가창에 그대로 넣었을 때의 평균 체결가가 중간가격(최우선 매수·매도호가 평균)보다
불리한 비율. 호가 간격(스프레드)의 절반도 여기에 포함된다.
"""

from __future__ import annotations

import time
from statistics import mean

from tradebot.upbit import UpbitClient


def fill_slippage(units: list[dict], amount_krw: float, side: str) -> float:
    """호가 단위 목록에서 amount_krw 만큼 시장가로 사고(buy)/팔(sell) 때의 슬리피지 비율."""
    best_ask = float(units[0]["ask_price"])
    best_bid = float(units[0]["bid_price"])
    mid = (best_ask + best_bid) / 2
    price_key, size_key = ("ask_price", "ask_size") if side == "buy" else ("bid_price", "bid_size")
    remaining, cost, qty = amount_krw, 0.0, 0.0
    for u in units:
        price, size = float(u[price_key]), float(u[size_key])
        take = min(remaining, price * size)
        cost += take
        qty += take / price
        remaining -= take
        if remaining <= 1e-9:
            break
    if remaining > 1e-9:
        raise ValueError("호가창 깊이가 주문 금액보다 얕습니다.")
    avg = cost / qty
    return (avg - mid) / mid if side == "buy" else (mid - avg) / mid


def measure(client: UpbitClient, markets: list[str], amount_krw: float, samples: int = 10,
            interval_sec: float = 3.0) -> dict[str, dict[str, float]]:
    """여러 번 호가창을 받아 매수·매도 슬리피지의 평균과 최대값을 돌려준다."""
    data: dict[str, dict[str, list[float]]] = {m: {"buy": [], "sell": []} for m in markets}
    for n in range(samples):
        for book in client.get_orderbook(markets):
            units = book["orderbook_units"]
            for side in ("buy", "sell"):
                data[book["market"]][side].append(fill_slippage(units, amount_krw, side))
        if n < samples - 1:
            time.sleep(interval_sec)
    return {
        m: {
            "buy_avg": mean(d["buy"]), "buy_max": max(d["buy"]),
            "sell_avg": mean(d["sell"]), "sell_max": max(d["sell"]),
        }
        for m, d in data.items()
    }
