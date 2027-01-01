import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import FakeTransport
from lumipod2ns.config import Config
from lumipod2ns.convert import devicestatus_doc
from lumipod2ns.main import _daemon_loop, _startup, poll_once, poll_with_reauth
from lumipod2ns.ns_client import NsClient, NsError
from lumipod2ns.state import BridgeState

FIXTURES = Path(__file__).parent / "fixtures"
DAY_MS = 86_400_000
NOW_MS = int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp() * 1000)

EXPECTED_FRONT_IDS = {
    "f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f1",
    "f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f2",
    "f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f3",
    "f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f7",
}
EXPECTED_TREATMENT_IDS = {
    "lumipod-ev-1001",
    "lumipod-ev-1002",
    "lumipod-ev-1003",
    "lumipod-bolus-pump-rec-0200",
}


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text())


def fixture_data():
    return {
        "cgmRecords": load_fixture("cgm_records.json"),
        "eventRecords": load_fixture("event_records.json"),
        "pumpRecords": load_fixture("pump_records.json"),
    }


def format_utc(epoch_ms):
    return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


class FakeLumi:
    def __init__(self, data):
        self.data = data
        self.token = None
        self.calls = 0

    def get_pump_cgm_data(self):
        self.calls += 1
        return self.data


class FakeNs:
    def __init__(self):
        self.entry_posts = []
        self.treatment_posts = []
        self.devicestatus_posts = []

    def post_entries(self, docs):
        self.entry_posts.append(list(docs))

    def post_treatments(self, docs):
        self.treatment_posts.append(list(docs))

    def post_devicestatus(self, doc):
        self.devicestatus_posts.append(doc)

    @property
    def entries(self):
        return [doc for batch in self.entry_posts for doc in batch]

    @property
    def treatments(self):
        return [doc for batch in self.treatment_posts for doc in batch]


def make_cfg(tmp_path, **overrides):
    values = {"state_path": str(tmp_path / "state.json")}
    values.update(overrides)
    return Config(**values)


def test_first_poll_emits_in_window_docs_then_second_poll_emits_zero_new(tmp_path):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    lumi = FakeLumi(fixture_data())
    ns = FakeNs()

    result = poll_once(cfg, state, lumi, ns, now_ms=NOW_MS)

    assert result == {"sgv": 4, "treatments": 4, "devicestatus": 1}
    assert {entry["identifier"] for entry in ns.entries} == {
        f"lumipod-cgm-{front_id}" for front_id in EXPECTED_FRONT_IDS
    }
    assert {treatment["identifier"] for treatment in ns.treatments} == (
        EXPECTED_TREATMENT_IDS
    )
    assert ns.devicestatus_posts == [devicestatus_doc(fixture_data()["pumpRecords"])]
    assert state.first_run_epoch_ms == NOW_MS
    assert set(state.seen_front_record_ids) == EXPECTED_FRONT_IDS
    assert state.seen_treatment_ids == EXPECTED_TREATMENT_IDS

    saved = BridgeState.load(cfg.state_path)
    assert saved.seen_front_record_ids == state.seen_front_record_ids
    assert saved.seen_treatment_ids == state.seen_treatment_ids
    assert saved.first_run_epoch_ms == NOW_MS

    lumi_again = FakeLumi(fixture_data())
    ns_again = FakeNs()
    second = poll_once(cfg, saved, lumi_again, ns_again, now_ms=NOW_MS)

    assert second == {"sgv": 0, "treatments": 0, "devicestatus": 1}
    assert ns_again.entry_posts == []
    assert ns_again.treatment_posts == []
    assert len(ns_again.devicestatus_posts) == 1


def test_devicestatus_sent_every_poll_not_deduped(tmp_path):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = FakeNs()

    for _ in range(3):
        result = poll_once(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)
        assert result["devicestatus"] == 1

    assert len(ns.devicestatus_posts) == 3
    assert len(ns.entry_posts) == 1
    assert len(ns.treatment_posts) == 1


def test_records_older_than_backfill_window_never_emitted(tmp_path):
    cfg = make_cfg(tmp_path, backfill_days=1)
    state = BridgeState.load(cfg.state_path)
    old = NOW_MS - 2 * DAY_MS
    new = NOW_MS - 3_600_000
    data = {
        "cgmRecords": [
            {
                "glucose": 100,
                "glucoseIsValid": 1,
                "appTime": format_utc(old),
                "appTimeZone": "UTC",
                "dstOffset": 0,
                "frontRecordId": "old-cgm",
            },
            {
                "glucose": 110,
                "glucoseIsValid": 1,
                "appTime": format_utc(new),
                "appTimeZone": "UTC",
                "dstOffset": 0,
                "frontRecordId": "new-cgm",
            },
        ],
        "eventRecords": [
            {
                "event": 513,
                "eventTime": format_utc(old),
                "eventTimeZone": "UTC",
                "autoIncrementColumn": 1,
                "totalBolusOrBasalId": 1.0,
                "durationOrTotalExtends": 0.0,
                "bolusRateOrRawValue": 1.0,
                "unitOrExtendsTime": 0,
            },
            {
                "event": 513,
                "eventTime": format_utc(new),
                "eventTimeZone": "UTC",
                "autoIncrementColumn": 2,
                "totalBolusOrBasalId": 1.5,
                "durationOrTotalExtends": 0.0,
                "bolusRateOrRawValue": 1.5,
                "unitOrExtendsTime": 0,
            },
        ],
        "pumpRecords": [
            {
                "pumpRecordId": "old-pump",
                "recordTime": format_utc(old),
                "recordTimeZone": "UTC",
                "dstOffset": 0,
                "bolusRate": 0.0,
                "basalRate": 0.0,
                "event": 0,
            },
            {
                "pumpRecordId": "new-pump",
                "recordTime": format_utc(new),
                "recordTimeZone": "UTC",
                "dstOffset": 0,
                "bolusRate": 0.0,
                "basalRate": 0.0,
                "event": 0,
            },
        ],
    }
    ns = FakeNs()

    result = poll_once(cfg, state, FakeLumi(data), ns, now_ms=NOW_MS)

    assert result == {"sgv": 1, "treatments": 1, "devicestatus": 1}
    assert [entry["identifier"] for entry in ns.entries] == ["lumipod-cgm-new-cgm"]
    assert [treatment["identifier"] for treatment in ns.treatments] == [
        "lumipod-ev-2"
    ]
    assert len(ns.devicestatus_posts) == 1
    assert state.seen_front_record_ids == ["new-cgm"]


def test_old_only_records_emit_nothing(tmp_path):
    cfg = make_cfg(tmp_path, backfill_days=1)
    state = BridgeState.load(cfg.state_path)
    old = NOW_MS - 2 * DAY_MS
    data = {
        "cgmRecords": [
            {
                "glucose": 100,
                "glucoseIsValid": 1,
                "appTime": format_utc(old),
                "appTimeZone": "UTC",
                "dstOffset": 0,
                "frontRecordId": "old-cgm",
            }
        ],
        "eventRecords": [
            {
                "event": 259,
                "eventTime": format_utc(old),
                "eventTimeZone": "UTC",
                "autoIncrementColumn": 9,
                "carbohydrate": 20,
            }
        ],
        "pumpRecords": [
            {
                "pumpRecordId": "old-pump",
                "recordTime": format_utc(old),
                "recordTimeZone": "UTC",
                "dstOffset": 0,
                "bolusRate": 0.0,
                "basalRate": 0.0,
                "event": 0,
            }
        ],
    }
    ns = FakeNs()

    result = poll_once(cfg, state, FakeLumi(data), ns, now_ms=NOW_MS)

    assert result == {"sgv": 0, "treatments": 0, "devicestatus": 0}
    assert ns.entry_posts == []
    assert ns.treatment_posts == []
    assert ns.devicestatus_posts == []


def test_upload_glucose_false_skips_entries(tmp_path):
    cfg = make_cfg(tmp_path, upload_glucose=False)
    state = BridgeState.load(cfg.state_path)
    ns = FakeNs()

    result = poll_once(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert result == {"sgv": 0, "treatments": 4, "devicestatus": 1}
    assert ns.entry_posts == []
    assert state.seen_front_record_ids == []
    assert len(ns.treatments) == 4


def test_emitted_treatment_ids_use_locked_identifiers(tmp_path):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = FakeNs()

    poll_once(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert ns.treatments
    for treatment in ns.treatments:
        assert treatment["enteredBy"] == "lumipod-ns-bridge"
        assert treatment["identifier"].startswith(
            ("lumipod-ev-", "lumipod-bolus-", "lumipod-tbr-")
        )
    assert {treatment["identifier"] for treatment in ns.treatments} == (
        EXPECTED_TREATMENT_IDS
    )


def test_seen_ids_not_marked_and_state_not_saved_when_post_fails(tmp_path):
    class FailingNs(FakeNs):
        def post_treatments(self, docs):
            raise RuntimeError("ns down")

    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)

    with pytest.raises(RuntimeError):
        poll_once(cfg, state, FakeLumi(fixture_data()), FailingNs(), now_ms=NOW_MS)

    assert state.seen_treatment_ids == set()
    assert state.seen_front_record_ids == []
    assert not Path(cfg.state_path).exists()


def test_poll_once_persists_and_reuses_token(tmp_path):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    lumi = FakeLumi(fixture_data())
    lumi.token = "session-token"

    poll_once(cfg, state, lumi, FakeNs(), now_ms=NOW_MS)

    saved = BridgeState.load(cfg.state_path)
    assert saved.token == "session-token"

    next_lumi = FakeLumi(fixture_data())
    poll_once(cfg, saved, next_lumi, FakeNs(), now_ms=NOW_MS)
    assert next_lumi.token == "session-token"


class ReauthFakeNs(FakeNs):
    def __init__(self, failures=1):
        super().__init__()
        self.failures = failures
        self.auth_calls = 0
        self.mode = "v3"

    def post_entries(self, docs):
        if self.failures > 0:
            self.failures -= 1
            raise NsError("NS POST /api/v1/entries failed: HTTP 401: Unauthorized", status=401)
        super().post_entries(docs)

    def detect_auth(self):
        self.auth_calls += 1
        self.mode = "v1"
        return self.mode


def test_poll_with_reauth_calls_detect_auth_once_and_retries_after_401(tmp_path):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = ReauthFakeNs(failures=1)

    result = poll_with_reauth(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert result == {"sgv": 4, "treatments": 4, "devicestatus": 1}
    assert ns.auth_calls == 1
    assert len(ns.entries) == 4
    assert ns.mode == "v1"


def test_poll_with_reauth_surfaces_second_consecutive_401(tmp_path):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = ReauthFakeNs(failures=2)

    with pytest.raises(NsError) as excinfo:
        poll_with_reauth(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert excinfo.value.status == 401
    assert ns.auth_calls == 1
    assert ns.entry_posts == []
    assert state.seen_treatment_ids == set()


def test_poll_with_reauth_does_not_retry_non_401_ns_error(tmp_path):
    class ServerErrorNs(FakeNs):
        def __init__(self):
            super().__init__()
            self.auth_calls = 0

        def post_entries(self, docs):
            raise NsError("NS POST /api/v1/entries failed: HTTP 500: boom", status=500)

        def detect_auth(self):
            self.auth_calls += 1
            return "v1"

    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = ServerErrorNs()

    with pytest.raises(NsError):
        poll_with_reauth(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert ns.auth_calls == 0


def test_poll_with_reauth_refreshes_real_ns_client_token_on_401(tmp_path):
    transport = FakeTransport(
        [
            (401, {}, b"Unauthorized"),
            (200, {}, b"jwt-token-1"),
            (401, {}, b"Unauthorized"),
            (401, {}, b"Unauthorized"),
            (200, {}, b"jwt-token-2"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    ns = NsClient("https://ns.example.test", "test-secret", transport=transport)
    assert ns.detect_auth() == "v3"

    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    result = poll_with_reauth(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert result == {"sgv": 4, "treatments": 4, "devicestatus": 1}
    assert ns.mode == "v3"
    assert ns.token == "jwt-token-2"
    post_requests = [
        request for request in transport.requests if request["method"] == "POST"
    ]
    assert len(post_requests) == 4
    assert post_requests[0]["headers"]["Authorization"] == "Bearer jwt-token-1"
    for request in post_requests[1:]:
        assert request["headers"]["Authorization"] == "Bearer jwt-token-2"


def test_daemon_loop_backoff_doubles_up_to_cap_and_resets_on_success(tmp_path):
    class FlakyLumi(FakeLumi):
        def __init__(self, data, failures):
            super().__init__(data)
            self.failures = failures

        def get_pump_cgm_data(self):
            if self.failures > 0:
                self.failures -= 1
                raise RuntimeError("vendor down")
            return super().get_pump_cgm_data()

    cfg = make_cfg(tmp_path, poll_interval_sec=10)
    state = BridgeState.load(cfg.state_path)
    lumi = FlakyLumi(fixture_data(), failures=3)
    ns = FakeNs()
    sleeps = []

    _daemon_loop(
        cfg,
        state,
        lumi,
        ns,
        on_startup=lambda: None,
        sleep=sleeps.append,
        now_fn=lambda: NOW_MS,
        max_iterations=5,
    )

    assert sleeps == [10, 20, 40, 10, 10]
    assert lumi.calls == 2
    assert len(ns.treatment_posts) == 1


def test_daemon_loop_caps_backoff_at_600_seconds(tmp_path):
    class DownLumi(FakeLumi):
        def get_pump_cgm_data(self):
            self.calls += 1
            raise RuntimeError("vendor down")

    cfg = make_cfg(tmp_path, poll_interval_sec=300)
    state = BridgeState.load(cfg.state_path)
    sleeps = []

    _daemon_loop(
        cfg,
        state,
        DownLumi(fixture_data()),
        FakeNs(),
        on_startup=lambda: None,
        sleep=sleeps.append,
        now_fn=lambda: NOW_MS,
        max_iterations=3,
    )

    assert sleeps == [300, 600, 600]


def test_daemon_loop_retries_startup_failure_before_polling(tmp_path):
    cfg = make_cfg(tmp_path, poll_interval_sec=10)
    state = BridgeState.load(cfg.state_path)
    lumi = FakeLumi(fixture_data())
    ns = FakeNs()
    sleeps = []
    startup_attempts = []

    def on_startup():
        startup_attempts.append(1)
        if len(startup_attempts) == 1:
            raise RuntimeError("ns probe failed")

    _daemon_loop(
        cfg,
        state,
        lumi,
        ns,
        on_startup=on_startup,
        sleep=sleeps.append,
        now_fn=lambda: NOW_MS,
        max_iterations=2,
    )

    assert len(startup_attempts) == 2
    assert lumi.calls == 1
    assert sleeps == [10, 10]


def test_poll_logs_skipped_unparseable_records_summary(tmp_path, caplog):
    from lumipod2ns import main as main_module

    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    recent = format_utc(NOW_MS - 60_000)
    data = {
        "cgmRecords": [
            {
                "glucose": 120,
                "glucoseIsValid": 1,
                "appTime": recent,
                "appTimeZone": "UTC",
                "dstOffset": 0,
                "frontRecordId": "good-cgm",
            },
            {
                "glucose": 130,
                "glucoseIsValid": 1,
                "appTime": recent,
                "appTimeZone": "Not/AZone",
                "dstOffset": 0,
                "frontRecordId": "bad-cgm",
            },
        ],
        "eventRecords": [
            {
                "event": 259,
                "eventTime": recent,
                "eventTimeZone": "UTC",
                "autoIncrementColumn": 1,
                "carbohydrate": 20,
            },
            {
                "event": 259,
                "eventTime": recent,
                "eventTimeZone": "Not/AZone",
                "autoIncrementColumn": 2,
                "carbohydrate": 15,
            },
        ],
        "pumpRecords": [],
    }
    ns = FakeNs()

    with caplog.at_level(logging.WARNING, logger="lumipod2ns.main"):
        result = poll_once(cfg, state, FakeLumi(data), ns, now_ms=NOW_MS)

    assert result["sgv"] == 1
    assert [entry["identifier"] for entry in ns.entries] == ["lumipod-cgm-good-cgm"]
    assert [t["identifier"] for t in ns.treatments] == ["lumipod-ev-1"]
    messages = [record.getMessage() for record in caplog.records]
    assert messages.count("skipped 2 unparseable vendor records") == 1


def test_poll_does_not_log_skip_summary_when_nothing_skipped(tmp_path, caplog):
    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = FakeNs()

    with caplog.at_level(logging.WARNING, logger="lumipod2ns.main"):
        poll_once(cfg, state, FakeLumi(fixture_data()), ns, now_ms=NOW_MS)

    assert not any(
        "unparseable vendor records" in record.getMessage()
        for record in caplog.records
    )


def test_load_state_passes_backfill_front_record_cap(tmp_path, monkeypatch):
    from lumipod2ns import main as main_module

    captured = {}

    def fake_load(path, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return BridgeState()

    monkeypatch.setattr(main_module.BridgeState, "load", staticmethod(fake_load))
    cfg = make_cfg(tmp_path, backfill_days=14)

    state = main_module._load_state(cfg)

    assert isinstance(state, BridgeState)
    assert captured == {"path": cfg.state_path, "front_record_cap": 10080}


def test_startup_logs_detected_auth_mode(tmp_path, caplog):
    class AuthNs(FakeNs):
        def __init__(self, mode):
            super().__init__()
            self.auth_mode = mode

        def detect_auth(self):
            return self.auth_mode

        def fetch_treatment_identifiers(self, count=500):
            return {"lumipod-ev-1001"}

    cfg = make_cfg(tmp_path)
    state = BridgeState.load(cfg.state_path)
    ns = AuthNs("v3")

    with caplog.at_level(logging.INFO, logger="lumipod2ns.main"):
        _startup(cfg, state, ns)

    assert any(
        "auth mode detected: v3" in record.getMessage() for record in caplog.records
    )
    assert state.seen_treatment_ids == {"lumipod-ev-1001"}


def test_startup_reconciles_only_when_state_file_missing(tmp_path):
    class ReconcileNs(FakeNs):
        def __init__(self):
            super().__init__()
            self.fetch_calls = 0

        def detect_auth(self):
            return "v1"

        def fetch_treatment_identifiers(self, count=500):
            self.fetch_calls += 1
            return {"lumipod-ev-1001"}

    cfg = make_cfg(tmp_path)
    fresh_state = BridgeState.load(cfg.state_path)
    ns = ReconcileNs()
    _startup(cfg, fresh_state, ns)
    assert ns.fetch_calls == 1
    assert fresh_state.seen_treatment_ids == {"lumipod-ev-1001"}

    fresh_state.save(cfg.state_path)
    loaded_state = BridgeState.load(cfg.state_path)
    ns_again = ReconcileNs()
    _startup(cfg, loaded_state, ns_again)
    assert ns_again.fetch_calls == 0
