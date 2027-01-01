import json
import logging
from pathlib import Path

from conftest import FakeTransport
from lumipod2ns import main as main_module
from lumipod2ns.lumipod_client import LumipodClient
from lumipod2ns.ns_client import NsClient

FIXTURES = Path(__file__).parent / "fixtures"
NS_URL = "https://ns.example.test"
ENTRY_URL = NS_URL + "/api/v1/entries"
TREATMENTS_URL = NS_URL + "/api/v1/treatments"
DEVICESTATUS_URL = NS_URL + "/api/v1/devicestatus"
RECONCILE_URL = (
    NS_URL
    + "/api/v1/treatments.json?count=500&find[enteredBy]=lumipod-ns-bridge"
)


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text())


def fixture_data():
    return {
        "cgmRecords": load_fixture("cgm_records.json"),
        "eventRecords": load_fixture("event_records.json"),
        "pumpRecords": load_fixture("pump_records.json"),
    }


def write_config(tmp_path, **overrides):
    values = {
        "lumipod_username": "lumipod-user",
        "lumipod_password": "placeholder-password",
        "ns_url": NS_URL,
        "ns_secret": "test-secret",
        "poll_interval_sec": 300,
        "backfill_days": 14,
        "upload_glucose": True,
        "state_path": str(tmp_path / "state.json"),
    }
    values.update(overrides)
    lines = ["[lumipod2ns]"]
    for key, value in values.items():
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, str):
            rendered = json.dumps(value)
        else:
            rendered = str(value)
        lines.append(f"{key} = {rendered}")
    config_path = tmp_path / "config.toml"
    config_path.write_text("\n".join(lines) + "\n")
    return config_path


def vendor_responses():
    return [
        (200, {}, json.dumps({"code": 200, "data": {"token": "tok-1"}}).encode()),
        (200, {}, json.dumps({"code": 200, "data": fixture_data()}).encode()),
    ]


def install_clients(monkeypatch, vendor_transport, ns_transport):
    monkeypatch.setattr(
        main_module,
        "_make_lumipod",
        lambda cfg: LumipodClient(
            cfg.lumipod_username,
            cfg.lumipod_password,
            transport=vendor_transport,
        ),
    )
    monkeypatch.setattr(
        main_module,
        "_make_ns",
        lambda cfg: NsClient(cfg.ns_url, cfg.ns_secret, transport=ns_transport),
    )


def test_once_exits_zero_after_one_poll(tmp_path, monkeypatch, caplog):
    config_path = write_config(tmp_path)
    vendor = FakeTransport(vendor_responses())
    ns = FakeTransport(
        [
            (200, {}, b'{"status":"ok"}'),
            (200, {}, b"[]"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    install_clients(monkeypatch, vendor, ns)

    with caplog.at_level(logging.INFO, logger="lumipod2ns.main"):
        rc = main_module.main(["--config", str(config_path), "--once"])

    assert rc == 0
    assert len(vendor.requests) == 2
    assert [request["url"] for request in ns.requests] == [
        NS_URL + "/api/v1/status.json",
        RECONCILE_URL,
        ENTRY_URL,
        TREATMENTS_URL,
        DEVICESTATUS_URL,
    ]
    assert any(
        "auth mode detected: v1" in record.getMessage() for record in caplog.records
    )
    saved = json.loads((tmp_path / "state.json").read_text())
    assert len(saved["seen_treatment_ids"]) == 4
    assert len(saved["seen_front_record_ids"]) == 4


def test_lost_state_reconciliation_prevents_duplicate_treatment_flood(
    tmp_path, monkeypatch
):
    config_path = write_config(tmp_path)
    state_path = tmp_path / "state.json"
    assert not state_path.exists()
    preloaded = [
        {"identifier": "lumipod-ev-1001", "enteredBy": "lumipod-ns-bridge"},
        {"identifier": "lumipod-ev-1002", "enteredBy": "lumipod-ns-bridge"},
        {"identifier": "other-foreign", "enteredBy": "someone-else"},
    ]
    vendor = FakeTransport(vendor_responses())
    ns = FakeTransport(
        [
            (200, {}, b'{"status":"ok"}'),
            (200, {}, json.dumps(preloaded).encode()),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    install_clients(monkeypatch, vendor, ns)

    rc = main_module.main(["--config", str(config_path), "--once"])

    assert rc == 0
    assert [request["url"] for request in ns.requests][0:2] == [
        NS_URL + "/api/v1/status.json",
        RECONCILE_URL,
    ]
    treatment_requests = [
        request for request in ns.requests if request["url"] == TREATMENTS_URL
    ]
    assert len(treatment_requests) == 1
    posted_ids = {
        doc["identifier"] for doc in treatment_requests[0]["json_body"]
    }
    assert "lumipod-ev-1001" not in posted_ids
    assert "lumipod-ev-1002" not in posted_ids
    assert posted_ids == {"lumipod-ev-1003", "lumipod-bolus-pump-rec-0200"}
    saved = json.loads(state_path.read_text())
    assert set(saved["seen_treatment_ids"]) == {
        "lumipod-ev-1001",
        "lumipod-ev-1002",
        "lumipod-ev-1003",
        "lumipod-bolus-pump-rec-0200",
    }


def test_dry_run_prints_json_lines_and_leaves_ns_untouched(
    tmp_path, monkeypatch, capsys
):
    config_path = write_config(tmp_path)
    vendor = FakeTransport(vendor_responses())
    ns = FakeTransport([])
    install_clients(monkeypatch, vendor, ns)

    rc = main_module.main(["--config", str(config_path), "--dry-run"])

    assert rc == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    docs = [json.loads(line) for line in lines]
    identifiers = {doc["identifier"] for doc in docs if "identifier" in doc}
    assert "lumipod-ev-1001" in identifiers
    assert "lumipod-bolus-pump-rec-0200" in identifiers
    assert any(doc.get("type") == "sgv" for doc in docs)
    assert any(doc.get("device") == "Lumipod" for doc in docs)
    assert ns.requests == []
    assert not (tmp_path / "state.json").exists()


def _set_env_only(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LUMIPOD2NS_LUMIPOD_USERNAME", "lumipod-user")
    monkeypatch.setenv("LUMIPOD2NS_LUMIPOD_PASSWORD", "placeholder-password")
    monkeypatch.setenv("LUMIPOD2NS_NS_URL", NS_URL)
    monkeypatch.setenv("LUMIPOD2NS_NS_SECRET", "test-secret")
    monkeypatch.setenv("LUMIPOD2NS_STATE_PATH", str(tmp_path / "state.json"))


def test_once_env_only_without_config_file_in_cwd(tmp_path, monkeypatch):
    assert not (tmp_path / "config.toml").exists()
    _set_env_only(monkeypatch, tmp_path)
    vendor = FakeTransport(vendor_responses())
    ns = FakeTransport(
        [
            (200, {}, b'{"status":"ok"}'),
            (200, {}, b"[]"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
            (200, {}, b"{}"),
        ]
    )
    install_clients(monkeypatch, vendor, ns)

    rc = main_module.main(["--once"])

    assert rc == 0
    assert len(vendor.requests) == 2
    assert [request["url"] for request in ns.requests] == [
        NS_URL + "/api/v1/status.json",
        RECONCILE_URL,
        ENTRY_URL,
        TREATMENTS_URL,
        DEVICESTATUS_URL,
    ]
    assert (tmp_path / "state.json").exists()


def test_explicit_missing_config_path_still_errors(tmp_path, monkeypatch, caplog):
    assert not (tmp_path / "config.toml").exists()
    _set_env_only(monkeypatch, tmp_path)
    vendor = FakeTransport([])
    ns = FakeTransport([])
    install_clients(monkeypatch, vendor, ns)

    with caplog.at_level(logging.ERROR, logger="lumipod2ns.main"):
        rc = main_module.main(["--config", str(tmp_path / "missing.toml"), "--once"])

    assert rc == 1
    assert vendor.requests == []
    assert ns.requests == []
    assert any("missing.toml" in record.getMessage() for record in caplog.records)


def test_forbidden_vendor_write_endpoints_never_appear_in_source():
    source_dir = Path(__file__).parents[1] / "src" / "lumipod2ns"
    files = sorted(source_dir.glob("*.py"))
    assert files
    offenders = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            code = line.split("#", 1)[0]
            for needle in ("remote-control", "savePumpData"):
                if needle in code:
                    offenders.append(f"{path.name}:{lineno}:{needle}")
    assert offenders == []
