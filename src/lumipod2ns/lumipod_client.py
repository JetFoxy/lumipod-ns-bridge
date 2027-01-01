from __future__ import annotations

from typing import Any, Protocol
from urllib.parse import urljoin

import requests

from lumipod2ns.envelope import EnvelopeError, decrypt_envelope, encrypt_request
from lumipod2ns.timeutil import current_dst_offset_sec, local_zone_name

DEFAULT_BASE_URL = "https://gateway.lumiflex.ru/backend/pump-cgm-sys/"
LOGIN_PATH = "user/loginByPassword"
PUMP_CGM_DATA_PATH = "pump-cgm/data"
_SUCCESS_CODES = frozenset({0, 200})
_SESSION_EXPIRED_CODES = frozenset(range(800, 807))
_ACCEPT_LANGUAGE = "ru-RU"


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], bytes]: ...


class RequestsTransport:
    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        response = requests.request(
            method, url, headers=headers, json=json_body, timeout=self.timeout
        )
        return (
            response.status_code,
            {key.lower(): value for key, value in response.headers.items()},
            response.content,
        )


class SessionExpiredError(Exception):
    pass


class LumipodApiError(RuntimeError):
    pass


def _header(headers: dict[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _as_code(payload: dict[str, Any]) -> int | None:
    code = payload.get("code")
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        return code
    if isinstance(code, str) and code.strip().lstrip("-").isdigit():
        return int(code.strip())
    return None


def _error_detail(payload: dict[str, Any], code: int | None) -> str:
    return f"code={code} msg={payload.get('msg')!r}"


class LumipodClient:
    def __init__(
        self,
        username: str,
        password: str,
        base_url: str = DEFAULT_BASE_URL,
        transport: Transport | None = None,
    ) -> None:
        self.username = username
        self.password = password
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self.transport = transport if transport is not None else RequestsTransport()
        self.token: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "platform": "android",
            "timeZone": local_zone_name(),
            "dstOffset": str(current_dst_offset_sec()),
            "Accept-Language": _ACCEPT_LANGUAGE,
            "version": "dev-ru",
            "encryption": "enabled",
        }
        if self.token:
            headers["token"] = self.token
        return headers

    def _request_json(
        self,
        method: str,
        path: str,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = urljoin(self.base_url, path)
        status, headers, body = self.transport.request(
            method, url, headers=self._headers(), json_body=json_body
        )
        refreshed = _header(headers, "token")
        if refreshed:
            self.token = refreshed
        return self._decode(status, headers, body)

    def _decode(
        self, status: int, headers: dict[str, str], body: bytes
    ) -> dict[str, Any]:
        encrypted = (_header(headers, "encryption") or "").strip().lower() == "enabled"
        try:
            payload = decrypt_envelope(body, encrypted=encrypted)
        except EnvelopeError as exc:
            raise LumipodApiError(f"HTTP {status}: undecodable response body") from exc
        code = _as_code(payload)
        if code in _SESSION_EXPIRED_CODES:
            return payload
        if not 200 <= status < 300:
            raise LumipodApiError(f"HTTP {status}: {_error_detail(payload, code)}")
        return payload

    def login(self) -> None:
        payload = self._request_json(
            "POST",
            LOGIN_PATH,
            encrypt_request({"username": self.username, "password": self.password}),
        )
        code = _as_code(payload)
        if code in _SESSION_EXPIRED_CODES:
            raise SessionExpiredError(f"login rejected: {_error_detail(payload, code)}")
        if code not in _SUCCESS_CODES:
            raise LumipodApiError(f"login failed: {_error_detail(payload, code)}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise LumipodApiError("login response missing data object")
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise LumipodApiError("login response missing data.token")
        self.token = token

    def get_pump_cgm_data(self) -> dict:
        if not self.token:
            self.login()
        payload = self._request_json("GET", PUMP_CGM_DATA_PATH)
        if _as_code(payload) in _SESSION_EXPIRED_CODES:
            self.login()
            payload = self._request_json("GET", PUMP_CGM_DATA_PATH)
            if _as_code(payload) in _SESSION_EXPIRED_CODES:
                code = _as_code(payload)
                raise SessionExpiredError(
                    f"session still expired after relogin: {_error_detail(payload, code)}"
                )
        code = _as_code(payload)
        if code not in _SUCCESS_CODES:
            raise LumipodApiError(
                f"pump-cgm/data failed: {_error_detail(payload, code)}"
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise LumipodApiError("pump-cgm/data response missing data object")
        return data
