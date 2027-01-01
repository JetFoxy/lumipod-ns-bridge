import base64
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

import lumipod2ns.envelope as envelope_module
from conftest import FakeTransport
from lumipod2ns.envelope import decrypt_envelope
from lumipod2ns.keys import RSA_PRIVATE_KEY_B64
from lumipod2ns.lumipod_client import (
    LumipodApiError,
    LumipodClient,
    SessionExpiredError,
)
from lumipod2ns.timeutil import parse_local_time

BASE_URL = "https://gateway.lumiflex.ru/backend/pump-cgm-sys/"
LOGIN_URL = BASE_URL + "user/loginByPassword"
DATA_URL = BASE_URL + "pump-cgm/data"


def _json_response(payload, status=200, headers=None):
    return status, dict(headers or {}), json.dumps(payload).encode()


def _encrypted_response(payload, status=200, headers=None):
    key = RSA.import_key(base64.b64decode("".join(RSA_PRIVATE_KEY_B64.split())))
    public_key = key.public_key()
    cipher = PKCS1_v1_5.new(public_key)
    chunk_size = public_key.size_in_bytes() - 11
    plain = json.dumps(payload).encode()
    encrypted = b"".join(
        cipher.encrypt(plain[i : i + chunk_size])
        for i in range(0, len(plain), chunk_size)
    )
    body = json.dumps(
        {"encryptData": base64.b64encode(encrypted).decode()}
    ).encode()
    return status, dict(headers or {}), body


def _make_client(transport):
    return LumipodClient(
        "lumipod-user", "placeholder-password", base_url=BASE_URL, transport=transport
    )


def _patch_public_key(monkeypatch):
    key = RSA.import_key(base64.b64decode("".join(RSA_PRIVATE_KEY_B64.split())))
    monkeypatch.setattr(envelope_module, "_public_key", lambda: key.public_key())


def _decrypt_request_body(body):
    return decrypt_envelope(json.dumps(body).encode(), encrypted=True)


def test_login_posts_credentials_and_stores_token(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    _patch_public_key(monkeypatch)
    transport = FakeTransport(
        [
            _json_response(
                {
                    "code": 200,
                    "data": {"token": "tok-1", "userId": 42, "username": "lumipod-user"},
                    "success": True,
                }
            )
        ]
    )
    client = _make_client(transport)

    client.login()

    assert client.token == "tok-1"
    request = transport.requests[0]
    assert request["method"] == "POST"
    assert request["url"] == LOGIN_URL
    assert set(request["json_body"]) == {"encryptData"}
    assert _decrypt_request_body(request["json_body"]) == {
        "username": "lumipod-user",
        "password": "placeholder-password",
    }


def test_login_encrypts_long_credentials_into_multiple_blocks(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    transport = FakeTransport(
        [_json_response({"code": 200, "data": {"token": "tok-1"}})]
    )
    client = LumipodClient(
        "lumipod-user", "p" * 200, base_url=BASE_URL, transport=transport
    )

    client.login()

    body = transport.requests[0]["json_body"]
    assert set(body) == {"encryptData"}
    raw = base64.b64decode(body["encryptData"])
    assert len(raw) % 128 == 0
    assert len(raw) > 128


@pytest.mark.parametrize("code", [0, 200])
def test_login_accepts_success_codes(monkeypatch, code):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    transport = FakeTransport(
        [_json_response({"code": code, "data": {"token": "tok-1"}})]
    )
    client = _make_client(transport)

    client.login()

    assert client.token == "tok-1"


def test_get_pump_cgm_data_plain_json_sends_all_headers(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    data = {
        "cgmRecords": [{"frontRecordId": "rec-1"}],
        "eventRecords": [],
        "pumpRecords": [],
    }
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response({"code": 200, "data": data}),
        ]
    )
    client = _make_client(transport)
    client.login()

    result = client.get_pump_cgm_data()

    assert result == data
    request = transport.requests[1]
    assert request["method"] == "GET"
    assert request["url"] == DATA_URL
    assert request["json_body"] is None
    headers = request["headers"]
    assert headers["token"] == "tok-1"
    assert headers["platform"] == "android"
    assert headers["timeZone"] == "Europe/Moscow"
    assert headers["dstOffset"] == "0"
    assert headers["Accept-Language"] == "ru-RU"
    assert headers["version"] == "dev-ru"
    assert headers["encryption"] == "enabled"


def test_get_pump_cgm_data_logs_in_when_token_missing(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    data = {"cgmRecords": [], "eventRecords": [], "pumpRecords": []}
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response({"code": 200, "data": data}),
        ]
    )
    client = _make_client(transport)

    assert client.get_pump_cgm_data() == data

    assert transport.requests[0]["url"] == LOGIN_URL
    assert transport.requests[1]["headers"]["token"] == "tok-1"


def test_get_pump_cgm_data_decrypts_encrypted_envelope(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    data = {
        "cgmRecords": [{"frontRecordId": "rec-1", "glucose": 120}],
        "eventRecords": [{"event": 513}],
        "pumpRecords": [{"pumpRecordId": "pump-1"}],
    }
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _encrypted_response(
                {"code": 200, "data": data}, headers={"encryption": "enabled"}
            ),
        ]
    )
    client = _make_client(transport)
    client.login()

    assert client.get_pump_cgm_data() == data


@pytest.mark.parametrize("expiry_code", [800, 806])
def test_session_expiry_relogins_once_and_retries(monkeypatch, expiry_code):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    _patch_public_key(monkeypatch)
    data = {"cgmRecords": [], "eventRecords": [], "pumpRecords": []}
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response({"code": expiry_code, "msg": "session expired"}),
            _json_response({"code": 200, "data": {"token": "tok-2"}}),
            _json_response({"code": 200, "data": data}),
        ]
    )
    client = _make_client(transport)
    client.login()

    assert client.get_pump_cgm_data() == data

    assert [r["method"] for r in transport.requests] == ["POST", "GET", "POST", "GET"]
    assert [r["url"] for r in transport.requests] == [
        LOGIN_URL,
        DATA_URL,
        LOGIN_URL,
        DATA_URL,
    ]
    assert set(transport.requests[2]["json_body"]) == {"encryptData"}
    assert _decrypt_request_body(transport.requests[2]["json_body"]) == {
        "username": "lumipod-user",
        "password": "placeholder-password",
    }
    assert transport.requests[3]["headers"]["token"] == "tok-2"
    assert client.token == "tok-2"


def test_second_consecutive_session_expiry_raises(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response({"code": 801, "msg": "session expired"}),
            _json_response({"code": 200, "data": {"token": "tok-2"}}),
            _json_response({"code": 801, "msg": "session expired"}),
        ]
    )
    client = _make_client(transport)
    client.login()

    with pytest.raises(SessionExpiredError):
        client.get_pump_cgm_data()

    assert len(transport.requests) == 4
    assert transport.responses == []


def test_session_expiry_response_without_encrypt_data_passes_through(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    data = {"cgmRecords": [], "eventRecords": [], "pumpRecords": []}
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response(
                {"code": 803, "msg": "session expired"},
                headers={"encryption": "enabled"},
            ),
            _json_response({"code": 200, "data": {"token": "tok-2"}}),
            _json_response({"code": 200, "data": data}),
        ]
    )
    client = _make_client(transport)
    client.login()

    assert client.get_pump_cgm_data() == data


def test_token_refreshed_from_response_header(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    data = {"cgmRecords": [], "eventRecords": [], "pumpRecords": []}
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response(
                {"code": 200, "data": data}, headers={"token": "tok-refreshed"}
            ),
        ]
    )
    client = _make_client(transport)
    client.login()

    client.get_pump_cgm_data()

    assert client.token == "tok-refreshed"


def test_non_success_code_raises_api_error(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")
    transport = FakeTransport(
        [
            _json_response({"code": 200, "data": {"token": "tok-1"}}),
            _json_response({"code": 500, "msg": "server error"}),
        ]
    )
    client = _make_client(transport)
    client.login()

    with pytest.raises(LumipodApiError):
        client.get_pump_cgm_data()


def test_parse_local_time_disambiguates_dst_fold_by_dst_offset():
    summer = parse_local_time("2026-10-25 02:30:00", "Europe/Berlin", 3600)
    winter = parse_local_time("2026-10-25 02:30:00", "Europe/Berlin", 0)

    assert winter - summer == 3_600_000
    assert summer == int(
        datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc).timestamp() * 1000
    )
    assert winter == int(
        datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc).timestamp() * 1000
    )


def test_parse_local_time_non_dst_zone_round_trips():
    ms = parse_local_time("2026-01-15 12:00:00", "Europe/Moscow", 0)

    assert ms == int(
        datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc).timestamp() * 1000
    )
    back = datetime.fromtimestamp(ms / 1000, tz=ZoneInfo("Europe/Moscow"))
    assert back.strftime("%Y-%m-%d %H:%M:%S") == "2026-01-15 12:00:00"


def test_parse_local_time_summer_wall_time():
    ms = parse_local_time("2026-07-15 12:00:00", "Europe/Berlin", 3600)

    assert ms == int(
        datetime(2026, 7, 15, 10, 0, tzinfo=timezone.utc).timestamp() * 1000
    )


def test_parse_local_time_empty_tz_falls_back_to_local_zone(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Moscow")

    ms = parse_local_time("2026-01-15 12:00:00", "", 0)

    assert ms == int(
        datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc).timestamp() * 1000
    )


def test_parse_local_time_rejects_ambiguous_time_without_matching_dst_offset():
    with pytest.raises(ValueError):
        parse_local_time("2026-10-25 02:30:00", "Europe/Berlin", 1800)


def test_parse_local_time_rejects_nonexistent_gap_time():
    with pytest.raises(ValueError):
        parse_local_time("2026-03-29 02:30:00", "Europe/Berlin", 0)
