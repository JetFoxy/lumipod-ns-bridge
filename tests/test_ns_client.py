import hashlib
import json

import pytest

from conftest import FakeTransport
from lumipod2ns.ns_client import NsClient, NsError

NS_URL = "https://ns.example.test"
SECRET = "test-secret"
SECRET_SHA1 = hashlib.sha1(SECRET.encode()).hexdigest()


def _json_response(payload, status=200, headers=None):
    return status, dict(headers or {}), json.dumps(payload).encode()


def _make_client(transport, url=NS_URL, secret=SECRET):
    return NsClient(url, secret, transport=transport)


def test_detect_auth_v1_probe_succeeds():
    transport = FakeTransport([_json_response({"status": "ok"})])
    client = _make_client(transport)

    assert client.detect_auth() == "v1"

    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request["method"] == "GET"
    assert request["url"] == NS_URL + "/api/v1/status.json"
    assert request["headers"]["api-secret"] == SECRET_SHA1
    assert "Authorization" not in request["headers"]
    assert request["json_body"] is None


def test_detect_auth_v1_uses_sha1_hex_of_secret():
    transport = FakeTransport([_json_response({"status": "ok"})])
    client = _make_client(transport)
    client.detect_auth()

    sent = transport.requests[0]["headers"]["api-secret"]
    assert sent == SECRET_SHA1
    assert len(sent) == 40


@pytest.mark.parametrize("probe_status", [401, 403])
def test_detect_auth_401_or_403_falls_back_to_v3_jwt(probe_status):
    transport = FakeTransport(
        [
            (probe_status, {}, b"Unauthorized"),
            (200, {}, b"jwt-token-123"),
        ]
    )
    client = _make_client(transport)

    assert client.detect_auth() == "v3"

    assert [r["method"] for r in transport.requests] == ["GET", "GET"]
    assert transport.requests[0]["url"] == NS_URL + "/api/v1/status.json"
    assert transport.requests[1]["url"] == (
        NS_URL + "/api/v2/authorization/request/" + SECRET
    )


def test_v3_posts_carry_bearer_authorization():
    transport = FakeTransport(
        [
            (401, {}, b"Unauthorized"),
            (200, {}, b"jwt-token-123"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    client.post_entries([{"type": "sgv", "sgv": 120}])
    client.post_treatments([{"eventType": "Correction Bolus", "insulin": 2.0}])
    client.post_devicestatus({"device": "Lumipod"})

    for request in transport.requests[2:]:
        assert request["headers"]["Authorization"] == "Bearer jwt-token-123"
        assert "api-secret" not in request["headers"]


def test_v1_posts_send_api_secret():

    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    entries = [{"type": "sgv", "sgv": 120}]
    treatments = [{"eventType": "Correction Bolus", "insulin": 2.0}]
    devicestatus = {"device": "Lumipod"}

    client.post_entries(entries)
    client.post_treatments(treatments)
    client.post_devicestatus(devicestatus)

    requests = transport.requests[1:]
    assert [r["method"] for r in requests] == ["POST", "POST", "POST"]
    assert [r["url"] for r in requests] == [
        NS_URL + "/api/v1/entries",
        NS_URL + "/api/v1/treatments",
        NS_URL + "/api/v1/devicestatus",
    ]
    for request in requests:
        assert request["headers"]["api-secret"] == SECRET_SHA1
        assert "Authorization" not in request["headers"]
    assert requests[0]["json_body"] == entries
    assert requests[1]["json_body"] == treatments
    assert requests[2]["json_body"] == devicestatus


def test_posts_autodetect_auth_when_not_probed():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (200, {}, b"{}"),
        ]
    )
    client = _make_client(transport)

    client.post_treatments([{"identifier": "lumipod-ev-1"}])

    assert transport.requests[0]["url"] == NS_URL + "/api/v1/status.json"
    assert transport.requests[1]["url"] == NS_URL + "/api/v1/treatments"


def test_detect_auth_caches_mode_within_client():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (200, {}, b"{}"),
        ]
    )
    client = _make_client(transport)

    assert client.detect_auth() == "v1"
    assert client.detect_auth() == "v1"
    client.post_entries([{"type": "sgv", "sgv": 100}])

    assert len(transport.requests) == 2


def test_fetch_treatment_identifiers_parses_list_and_filters_entered_by():
    payload = [
        {"identifier": "lumipod-ev-1", "enteredBy": "lumipod-ns-bridge"},
        {"identifier": "other-1", "enteredBy": "someone-else"},
        {"identifier": "lumipod-ev-2", "enteredBy": "lumipod-ns-bridge"},
        {"enteredBy": "lumipod-ns-bridge"},
    ]
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            _json_response(payload),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    identifiers = client.fetch_treatment_identifiers()

    assert identifiers == {"lumipod-ev-1", "lumipod-ev-2"}
    request = transport.requests[1]
    assert request["method"] == "GET"
    assert request["url"] == (
        NS_URL
        + "/api/v1/treatments.json?count=500&find[enteredBy]=lumipod-ns-bridge"
    )
    assert request["headers"]["api-secret"] == SECRET_SHA1


def test_fetch_treatment_identifiers_uses_requested_count():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            _json_response([]),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    assert client.fetch_treatment_identifiers(count=25) == set()
    assert transport.requests[1]["url"] == (
        NS_URL
        + "/api/v1/treatments.json?count=25&find[enteredBy]=lumipod-ns-bridge"
    )


def test_fetch_treatment_identifiers_v3_carries_bearer():
    transport = FakeTransport(
        [
            (401, {}, b"Unauthorized"),
            (200, {}, b"jwt-token-456"),
            _json_response(
                [{"identifier": "lumipod-ev-3", "enteredBy": "lumipod-ns-bridge"}]
            ),
        ]
    )
    client = _make_client(transport)

    assert client.fetch_treatment_identifiers() == {"lumipod-ev-3"}
    assert transport.requests[2]["headers"]["Authorization"] == "Bearer jwt-token-456"


@pytest.mark.parametrize("status", [400, 401, 500])
def test_post_non_2xx_raises_ns_error(status):
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (status, {}, b"boom"),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    with pytest.raises(NsError) as excinfo:
        client.post_entries([{"type": "sgv", "sgv": 120}])

    assert str(status) in str(excinfo.value)


def test_fetch_non_2xx_raises_ns_error():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (503, {}, b"unavailable"),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    with pytest.raises(NsError):
        client.fetch_treatment_identifiers()


def test_detect_auth_other_error_raises_ns_error():
    transport = FakeTransport([(500, {}, b"boom")])
    client = _make_client(transport)

    with pytest.raises(NsError):
        client.detect_auth()


def test_detect_auth_jwt_request_failure_raises_ns_error():
    transport = FakeTransport(
        [
            (401, {}, b"Unauthorized"),
            (500, {}, b"boom"),
        ]
    )
    client = _make_client(transport)

    with pytest.raises(NsError):
        client.detect_auth()


def test_fetch_treatment_identifiers_empty_body_returns_empty_set():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (200, {}, b""),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    assert client.fetch_treatment_identifiers() == set()


def test_fetch_treatment_identifiers_non_list_raises_ns_error():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            _json_response({"status": 500}),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()

    with pytest.raises(NsError):
        client.fetch_treatment_identifiers()


def test_post_entries_chunks_batches_of_250():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()
    docs = [{"identifier": f"e{index}"} for index in range(600)]

    client.post_entries(docs)

    posts = [request for request in transport.requests if request["method"] == "POST"]
    assert [len(request["json_body"]) for request in posts] == [250, 250, 100]
    assert all(request["url"] == NS_URL + "/api/v1/entries" for request in posts)
    assert [doc for request in posts for doc in request["json_body"]] == docs


def test_post_entries_raises_on_first_failing_batch():
    transport = FakeTransport(
        [
            _json_response({"status": "ok"}),
            (200, {}, b"{}"),
            (500, {}, b"boom"),
            (200, {}, b"{}"),
        ]
    )
    client = _make_client(transport)
    client.detect_auth()
    docs = [{"identifier": f"e{index}"} for index in range(600)]

    with pytest.raises(NsError):
        client.post_entries(docs)

    posts = [request for request in transport.requests if request["method"] == "POST"]
    assert len(posts) == 2
    assert len(transport.responses) == 1


def test_empty_batches_make_no_http_requests():
    transport = FakeTransport([_json_response({"status": "ok"})])
    client = _make_client(transport)
    client.detect_auth()

    client.post_entries([])
    client.post_treatments([])

    assert len(transport.requests) == 1


def test_base_url_trailing_slash_normalized():
    transport = FakeTransport([_json_response({"status": "ok"})])
    client = _make_client(transport, url=NS_URL + "/")

    client.detect_auth()

    assert transport.requests[0]["url"] == NS_URL + "/api/v1/status.json"
