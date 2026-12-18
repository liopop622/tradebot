import hashlib
from urllib.parse import urlencode

import jwt
import pytest

from tradebot.upbit import UpbitAPIError, UpbitClient


class FakeResp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, params=None, headers=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": params, "headers": headers})
        return self.responses.pop(0)


def client(responses, **kw):
    return UpbitClient("ak", "s" * 32, session=FakeSession(responses), requests_per_second=1000, backoff=0, **kw)


def test_get_candles_builds_request():
    c = client([FakeResp(200, [{"market": "KRW-BTC"}])])
    c.get_candles("KRW-BTC", "minute60", count=500, to="2024-01-01T00:00:00Z")
    call = c.session.calls[0]
    assert call["url"].endswith("/v1/candles/minutes/60")
    assert call["params"] == {"market": "KRW-BTC", "count": 200, "to": "2024-01-01T00:00:00Z"}
    assert "Authorization" not in call["headers"]


def test_invalid_interval():
    with pytest.raises(ValueError):
        client([]).get_candles("KRW-BTC", "minute7")


def test_retries_on_429_then_succeeds():
    c = client([FakeResp(429, {"error": {"message": "too many"}}), FakeResp(200, [{"ok": 1}])])
    assert c.get_ticker("KRW-BTC") == [{"ok": 1}]
    assert len(c.session.calls) == 2


def test_gives_up_after_max_retries():
    c = client([FakeResp(503, {})] * 3, max_retries=2)
    with pytest.raises(UpbitAPIError) as e:
        c.get_ticker(["KRW-BTC", "KRW-ETH"])
    assert e.value.status == 503


def test_client_error_not_retried():
    c = client([FakeResp(400, {"error": {"name": "invalid_market", "message": "bad market"}})])
    with pytest.raises(UpbitAPIError, match="bad market"):
        c.get_ticker("KRW-NOPE")
    assert len(c.session.calls) == 1


def test_auth_header_with_query_hash():
    c = client([])
    params = {"market": "KRW-BTC", "states[]": ["wait", "watch"]}
    token = c._auth_header(params)["Authorization"].split()[1]
    payload = jwt.decode(token, "s" * 32, algorithms=["HS256"])
    assert payload["access_key"] == "ak"
    assert payload["query_hash"] == hashlib.sha512(urlencode(params, doseq=True).encode()).hexdigest()
    assert payload["query_hash_alg"] == "SHA512"


def test_accounts_requires_keys(monkeypatch):
    monkeypatch.delenv("UPBIT_ACCESS_KEY", raising=False)
    monkeypatch.delenv("UPBIT_SECRET_KEY", raising=False)
    c = UpbitClient(session=FakeSession([]), backoff=0)
    with pytest.raises(UpbitAPIError, match="API 키"):
        c.get_accounts()
