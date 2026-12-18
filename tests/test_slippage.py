import pytest

from tradebot.data.slippage import fill_slippage

UNITS = [
    {"ask_price": 101, "ask_size": 1, "bid_price": 99, "bid_size": 1},
    {"ask_price": 102, "ask_size": 10, "bid_price": 98, "bid_size": 10},
]


def test_small_order_pays_half_spread():
    assert fill_slippage(UNITS, 50, "buy") == pytest.approx(0.01)   # 101 vs mid 100
    assert fill_slippage(UNITS, 50, "sell") == pytest.approx(0.01)


def test_large_order_walks_the_book():
    # 101원어치 1개 + 102원어치 나머지
    s = fill_slippage(UNITS, 101 + 204, "buy")
    avg = 305 / (1 + 2)
    assert s == pytest.approx((avg - 100) / 100)


def test_book_too_thin():
    with pytest.raises(ValueError):
        fill_slippage(UNITS, 10_000, "buy")
