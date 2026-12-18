"""업비트 REST API 클라이언트 (requests + PyJWT 직접 구현).

- 시세 조회(인증 불필요): 마켓 목록, 현재가, 호가, 분/일/주 캔들
- 계정 조회(인증 필요): 보유 자산
- 요청 수 제한을 지키도록 요청 간격을 두고, 429·5xx·네트워크 오류는 재시도한다.

주문 기능은 아직 넣지 않았다 (F3 모의 거래·F5 리스크 관리 이후 추가 예정).
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlencode

import jwt
import requests

BASE_URL = "https://api.upbit.com/v1"

# 캔들 단위 이름 -> API 경로
CANDLE_PATHS = {
    "minute1": "candles/minutes/1",
    "minute3": "candles/minutes/3",
    "minute5": "candles/minutes/5",
    "minute10": "candles/minutes/10",
    "minute15": "candles/minutes/15",
    "minute30": "candles/minutes/30",
    "minute60": "candles/minutes/60",
    "minute240": "candles/minutes/240",
    "day": "candles/days",
    "week": "candles/weeks",
}

RETRY_STATUS = {429, 500, 502, 503, 504}


class UpbitAPIError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"Upbit API error {status}: {message}")
        self.status = status


class _RateLimiter:
    """요청 사이에 최소 간격을 두는 단순한 제한기 (스레드 안전)."""

    def __init__(self, per_second: float):
        self.min_interval = 1.0 / per_second
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._last + self.min_interval - now
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()


class UpbitClient:
    def __init__(
        self,
        access_key: str | None = None,
        secret_key: str | None = None,
        *,
        session: requests.Session | None = None,
        requests_per_second: float = 8.0,  # 시세 API 제한(초당 10회)보다 여유 있게
        max_retries: int = 4,
        backoff: float = 0.5,
        timeout: float = 10.0,
    ):
        self.access_key = access_key or os.environ.get("UPBIT_ACCESS_KEY")
        self.secret_key = secret_key or os.environ.get("UPBIT_SECRET_KEY")
        self.session = session or requests.Session()
        self.limiter = _RateLimiter(requests_per_second)
        self.max_retries = max_retries
        self.backoff = backoff
        self.timeout = timeout

    # ------------------------------------------------------------------ 공통
    def _auth_header(self, params: dict[str, Any] | None) -> dict[str, str]:
        if not (self.access_key and self.secret_key):
            raise UpbitAPIError(0, "API 키가 없습니다. UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY 를 설정하세요.")
        payload: dict[str, Any] = {"access_key": self.access_key, "nonce": str(uuid.uuid4())}
        if params:
            query = urlencode(params, doseq=True).encode()
            payload["query_hash"] = hashlib.sha512(query).hexdigest()
            payload["query_hash_alg"] = "SHA512"
        token = jwt.encode(payload, self.secret_key, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None, *, auth: bool = False) -> Any:
        url = f"{BASE_URL}/{path}"
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            headers = {"Accept": "application/json"}
            if auth:
                headers.update(self._auth_header(params))  # nonce는 요청마다 새로
            try:
                resp = self.session.request(method, url, params=params, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                last_error = e
            else:
                if resp.status_code < 400:
                    return resp.json()
                message = _error_message(resp)
                if resp.status_code not in RETRY_STATUS:
                    raise UpbitAPIError(resp.status_code, message)
                last_error = UpbitAPIError(resp.status_code, message)
            if attempt < self.max_retries:
                time.sleep(self.backoff * (2**attempt))
        assert last_error is not None
        if isinstance(last_error, UpbitAPIError):
            raise last_error
        raise UpbitAPIError(0, f"네트워크 오류: {last_error}")

    # -------------------------------------------------------------- 시세 조회
    def get_markets(self, quote: str | None = "KRW") -> list[dict]:
        markets = self._request("GET", "market/all", {"isDetails": "false"})
        if quote:
            markets = [m for m in markets if m["market"].startswith(f"{quote}-")]
        return markets

    def get_ticker(self, markets: str | list[str]) -> list[dict]:
        return self._request("GET", "ticker", {"markets": _join(markets)})

    def get_orderbook(self, markets: str | list[str]) -> list[dict]:
        return self._request("GET", "orderbook", {"markets": _join(markets)})

    def get_candles(self, market: str, interval: str = "day", count: int = 200, to: str | None = None) -> list[dict]:
        """캔들 최대 200개를 최신순으로 반환한다. to는 마지막 캔들 시각(미포함, UTC 기준 ISO 형식)."""
        if interval not in CANDLE_PATHS:
            raise ValueError(f"지원하지 않는 캔들 단위: {interval} (가능: {', '.join(CANDLE_PATHS)})")
        params: dict[str, Any] = {"market": market, "count": min(count, 200)}
        if to:
            params["to"] = to
        return self._request("GET", CANDLE_PATHS[interval], params)

    # -------------------------------------------------------------- 계정 조회
    def get_accounts(self) -> list[dict]:
        """보유 자산 조회 (인증 필요, 조회 권한만 있으면 됨)."""
        return self._request("GET", "accounts", auth=True)


def _join(markets: str | list[str]) -> str:
    return markets if isinstance(markets, str) else ",".join(markets)


def _error_message(resp: requests.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error", {}) if isinstance(body, dict) else {}
        return err.get("message") or err.get("name") or resp.text
    except ValueError:
        return resp.text
