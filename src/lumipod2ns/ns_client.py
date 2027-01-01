from __future__ import annotations

import hashlib
import json
from typing import Any
from urllib.parse import quote

from lumipod2ns.lumipod_client import RequestsTransport, Transport

ENTERED_BY = "lumipod-ns-bridge"
_STATUS_PATH = "/api/v1/status.json"
_AUTH_REQUEST_PATH = "/api/v2/authorization/request/"
_ENTRIES_PATH = "/api/v1/entries"
_TREATMENTS_PATH = "/api/v1/treatments"
_DEVICESTATUS_PATH = "/api/v1/devicestatus"
_TREATMENTS_JSON_PATH = "/api/v1/treatments.json"
_ENTRIES_BATCH_SIZE = 250


class NsError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _body_snippet(body: bytes, limit: int = 200) -> str:
    text = body.decode("utf-8", errors="replace").strip()
    if len(text) > limit:
        return text[:limit] + "..."
    return text


def _parse_token(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    if text.startswith('"') or text.startswith("{"):
        try:
            decoded = json.loads(text)
        except ValueError:
            return text
        if isinstance(decoded, str):
            return decoded.strip()
        if isinstance(decoded, dict):
            token = decoded.get("token") or decoded.get("access_token")
            if isinstance(token, str):
                return token.strip()
        return text
    return text


class NsClient:
    def __init__(
        self,
        url: str,
        secret: str,
        transport: Transport | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.secret = secret
        self._api_secret = hashlib.sha1(secret.encode("utf-8")).hexdigest()
        self.transport = transport if transport is not None else RequestsTransport()
        self.mode: str | None = None
        self.token: str | None = None

    def _send(
        self,
        method: str,
        path: str,
        headers: dict[str, str],
        json_body: Any = None,
    ) -> tuple[int, dict[str, str], bytes]:
        return self.transport.request(
            method, self.url + path, headers=headers, json_body=json_body
        )

    def _request_jwt(self) -> str:
        path = _AUTH_REQUEST_PATH + quote(self.secret, safe="")
        status, _, body = self._send("GET", path, {})
        if not 200 <= status < 300:
            raise NsError(
                f"NS v3 authorization failed: HTTP {status}: {_body_snippet(body)}",
                status=status,
            )
        token = _parse_token(body)
        if not token:
            raise NsError("NS v3 authorization response missing token")
        return token

    def detect_auth(self) -> str:
        if self.mode is not None:
            return self.mode
        status, _, body = self._send(
            "GET", _STATUS_PATH, {"api-secret": self._api_secret}
        )
        if 200 <= status < 300:
            self.mode = "v1"
            return self.mode
        if status in (401, 403):
            self.token = self._request_jwt()
            self.mode = "v3"
            return self.mode
        raise NsError(
            f"NS auth probe failed: HTTP {status}: {_body_snippet(body)}",
            status=status,
        )

    def _auth_headers(self, mode: str) -> dict[str, str]:
        if mode == "v1":
            return {"api-secret": self._api_secret}
        if mode == "v3":
            if not self.token:
                self.token = self._request_jwt()
            return {"Authorization": f"Bearer {self.token}"}
        raise NsError(f"unknown NS auth mode: {mode!r}")

    def _authorized(
        self,
        method: str,
        path: str,
        json_body: Any = None,
    ) -> bytes:
        mode = self.mode if self.mode is not None else self.detect_auth()
        status, _, body = self._send(
            method, path, self._auth_headers(mode), json_body=json_body
        )
        if not 200 <= status < 300:
            raise NsError(
                f"NS {method} {path} failed: HTTP {status}: {_body_snippet(body)}",
                status=status,
            )
        return body

    def post_entries(self, docs: list[dict]) -> None:
        if not docs:
            return
        for start in range(0, len(docs), _ENTRIES_BATCH_SIZE):
            self._authorized(
                "POST", _ENTRIES_PATH, docs[start : start + _ENTRIES_BATCH_SIZE]
            )

    def post_treatments(self, docs: list[dict]) -> None:
        if not docs:
            return
        self._authorized("POST", _TREATMENTS_PATH, docs)

    def post_devicestatus(self, doc: dict) -> None:
        self._authorized("POST", _DEVICESTATUS_PATH, doc)

    def fetch_treatment_identifiers(self, count: int = 500) -> set[str]:
        path = (
            f"{_TREATMENTS_JSON_PATH}?count={int(count)}"
            f"&find[enteredBy]={ENTERED_BY}"
        )
        body = self._authorized("GET", path)
        text = body.decode("utf-8", errors="replace").strip()
        if not text:
            return set()
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise NsError(f"NS {path} returned invalid JSON") from exc
        if not isinstance(payload, list):
            raise NsError(f"NS {path} returned non-list JSON: {type(payload).__name__}")
        return {
            item["identifier"]
            for item in payload
            if isinstance(item, dict)
            and item.get("enteredBy") == ENTERED_BY
            and isinstance(item.get("identifier"), str)
            and item["identifier"]
        }
