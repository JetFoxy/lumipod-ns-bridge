import json
from pathlib import Path

from lumipod2ns.convert import (
    bolus_treatments,
    integrated_bolus_treatments,
    sgv_entries,
)

FIXTURE = Path(__file__).parent / "fixtures" / "cgm_records.json"
EVENT_FIXTURE = Path(__file__).parent / "fixtures" / "event_records.json"
PUMP_FIXTURE = Path(__file__).parent / "fixtures" / "pump_records.json"


def load_records():
    return json.loads(FIXTURE.read_text())


def load_event_records():
    return json.loads(EVENT_FIXTURE.read_text())


def load_pump_records():
    return json.loads(PUMP_FIXTURE.read_text())


def test_sgv_entries_filters_sorts_and_maps_fields():
    entries = sgv_entries(load_records())

    assert [e["sgv"] for e in entries] == [95, 1000, 120, 140]
    assert [e["date"] for e in entries] == [
        1798779600000,
        1798783200000,
        1798786800000,
        1798801200000,
    ]
    assert [e["dateString"] for e in entries] == [
        "2027-01-01T05:00:00.000Z",
        "2027-01-01T06:00:00.000Z",
        "2027-01-01T07:00:00.000Z",
        "2027-01-01T11:00:00.000Z",
    ]
    assert [e["identifier"] for e in entries] == [
        "lumipod-cgm-f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f2",
        "lumipod-cgm-f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f7",
        "lumipod-cgm-f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f1",
        "lumipod-cgm-f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f3",
    ]
    assert all(isinstance(e["sgv"], int) for e in entries)


def test_sgv_entry_shape():
    entries = sgv_entries(load_records())
    assert entries[0] == {
        "type": "sgv",
        "sgv": 95,
        "date": 1798779600000,
        "dateString": "2027-01-01T05:00:00.000Z",
        "device": "Lumipod",
        "app": "lumipod-ns-bridge",
        "identifier": "lumipod-cgm-f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f2",
    }


def test_upload_false_returns_empty():
    assert sgv_entries(load_records(), upload=False) == []


def test_empty_input_returns_empty():
    assert sgv_entries([]) == []


def test_bolus_treatment_from_513_event():
    treatments = bolus_treatments(load_event_records())

    assert len(treatments) == 2
    first = treatments[0]
    assert first["eventType"] == "Correction Bolus"
    assert first["insulin"] == 2.0
    assert first["duration"] == 30.0
    assert first["notes"] == "extended=0.5U immediate=1.5U"
    assert first["date"] == 1798786800000
    assert first["enteredBy"] == "lumipod-ns-bridge"
    assert first["identifier"] == "lumipod-ev-1001"


def test_extended_bolus_zero_duration_omits_duration_key():
    treatments = bolus_treatments(load_event_records())

    edge = treatments[1]
    assert edge["insulin"] == 1.5
    assert edge["identifier"] == "lumipod-ev-1002"
    assert "duration" not in edge


def test_bolus_treatments_ignores_non_513_events():
    events = [
        {
            "event": 259,
            "eventTime": "2027-01-01 10:05:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 1003,
            "carbohydrate": 30,
        }
    ]
    assert bolus_treatments(events) == []
    assert bolus_treatments([]) == []


def test_integrated_bolus_constant_rate_over_two_samples():
    records = [
        {
            "pumpRecordId": "pump-rec-a",
            "recordTime": "2027-01-01 14:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-b",
            "recordTime": "2027-01-01 14:30:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
    ]
    treatments = integrated_bolus_treatments(records, [])

    assert len(treatments) == 1
    assert treatments[0]["insulin"] == 0.5
    assert treatments[0]["date"] == 1798801200000
    assert treatments[0]["identifier"] == "lumipod-bolus-pump-rec-a"
    assert treatments[0]["eventType"] == "Correction Bolus"
    assert treatments[0]["enteredBy"] == "lumipod-ns-bridge"


def test_integrated_bolus_fixture_filters_prime_rewind_windows_and_high_doses():
    events = bolus_treatments(load_event_records())
    treatments = integrated_bolus_treatments(load_pump_records(), events)

    assert [t["identifier"] for t in treatments] == ["lumipod-bolus-pump-rec-0200"]
    assert treatments[0]["insulin"] == 0.75
    assert treatments[0]["date"] == 1798801200000


def test_integrated_bolus_skips_prime_opened_run():
    records = [
        {
            "pumpRecordId": "pump-rec-prime",
            "recordTime": "2027-01-01 16:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 263936,
        },
        {
            "pumpRecordId": "pump-rec-prime-2",
            "recordTime": "2027-01-01 16:30:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, []) == []


def test_integrated_bolus_skips_rewind_opened_run():
    records = [
        {
            "pumpRecordId": "pump-rec-rewind",
            "recordTime": "2027-01-01 17:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 264192,
        },
        {
            "pumpRecordId": "pump-rec-rewind-2",
            "recordTime": "2027-01-01 17:15:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, []) == []


def test_integrated_bolus_run_overlapping_513_window_suppressed():
    events = bolus_treatments(load_event_records())
    records = [
        {
            "pumpRecordId": "pump-rec-near",
            "recordTime": "2027-01-01 09:58:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-near-2",
            "recordTime": "2027-01-01 09:59:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, events) == []


def test_integrated_bolus_run_outside_513_window_kept():
    events = bolus_treatments(load_event_records())
    records = [
        {
            "pumpRecordId": "pump-rec-far",
            "recordTime": "2027-01-01 10:02:01",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-far-2",
            "recordTime": "2027-01-01 10:32:01",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    treatments = integrated_bolus_treatments(records, events)

    assert [t["identifier"] for t in treatments] == ["lumipod-bolus-pump-rec-far"]
    assert treatments[0]["insulin"] == 0.5


def test_integrated_bolus_sparse_run_closing_sample_within_513_window_suppressed():
    events = bolus_treatments(load_event_records())
    records = [
        {
            "pumpRecordId": "pump-rec-sparse",
            "recordTime": "2027-01-01 09:57:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-sparse-2",
            "recordTime": "2027-01-01 10:01:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, events) == []


def test_integrated_bolus_suppression_window_exact_boundary():
    events = bolus_treatments(load_event_records())
    records = [
        {
            "pumpRecordId": "pump-rec-edge",
            "recordTime": "2027-01-01 09:50:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-edge-2",
            "recordTime": "2027-01-01 09:58:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, events) == []


def test_integrated_bolus_just_before_513_window_kept():
    events = bolus_treatments(load_event_records())
    records = [
        {
            "pumpRecordId": "pump-rec-before",
            "recordTime": "2027-01-01 09:50:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-before-2",
            "recordTime": "2027-01-01 09:57:59",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    treatments = integrated_bolus_treatments(records, events)

    assert [t["identifier"] for t in treatments] == ["lumipod-bolus-pump-rec-before"]


def test_integrated_bolus_drops_dose_above_35():
    records = [
        {
            "pumpRecordId": "pump-rec-high",
            "recordTime": "2027-01-01 19:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 5680.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-high-2",
            "recordTime": "2027-01-01 20:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, []) == []


def test_integrated_bolus_keeps_dose_equal_35():
    records = [
        {
            "pumpRecordId": "pump-rec-limit",
            "recordTime": "2027-01-01 19:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 5600.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-limit-2",
            "recordTime": "2027-01-01 20:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    treatments = integrated_bolus_treatments(records, [])

    assert [t["insulin"] for t in treatments] == [35.0]


def test_integrated_bolus_drops_nonpositive_dose():
    records = [
        {
            "pumpRecordId": "pump-rec-zero",
            "recordTime": "2027-01-01 21:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-rec-zero-2",
            "recordTime": "2027-01-01 21:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
    ]
    assert integrated_bolus_treatments(records, []) == []


def test_integrated_bolus_empty_input():
    assert integrated_bolus_treatments([], []) == []
