import json
from pathlib import Path

from lumipod2ns.convert import (
    bolus_treatments,
    devicestatus_doc,
    integrated_bolus_treatments,
    other_treatments,
    sgv_entries,
    tbr_treatments,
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


def _tbr_event(
    auto_id,
    event_time,
    *,
    code=112,
    unit_or_extends=None,
    rate=0,
    duration_sec=0,
):
    event = {
        "event": code,
        "eventTime": event_time,
        "eventTimeZone": "Europe/Moscow",
        "autoIncrementColumn": auto_id,
    }
    if unit_or_extends is not None:
        event["unitOrExtendsTime"] = unit_or_extends
        event["bolusRateOrRawValue"] = rate
        event["durationOrTotalExtends"] = duration_sec
    return event


def _pump_record(pump_id, record_time, *, basal_rate=0.0, event=0):
    return {
        "pumpRecordId": pump_id,
        "recordTime": record_time,
        "recordTimeZone": "Europe/Moscow",
        "dstOffset": 0,
        "bolusRate": 0.0,
        "basalRate": basal_rate,
        "event": event,
    }


def test_tbr_absolute_112_event():
    events = [
        _tbr_event(
            2001,
            "2027-01-01 10:00:00",
            unit_or_extends=1,
            rate=160.0,
            duration_sec=3600,
        )
    ]
    treatments = tbr_treatments(events, [])

    assert len(treatments) == 1
    treatment = treatments[0]
    assert treatment["eventType"] == "Temp Basal"
    assert treatment["duration"] == 60.0
    assert treatment["date"] == 1798786800000
    assert treatment["absolute"] == 1.0
    assert treatment["identifier"] == "lumipod-ev-2001"
    assert treatment["enteredBy"] == "lumipod-ns-bridge"
    assert "lumipod" not in treatment


def test_tbr_percent_112_uses_nearest_basal_context():
    events = [
        _tbr_event(
            2002,
            "2027-01-01 10:00:00",
            unit_or_extends=2,
            rate=150,
            duration_sec=1800,
        )
    ]
    records = [_pump_record("pump-rec-ctx", "2027-01-01 09:50:00", basal_rate=160.0)]
    treatments = tbr_treatments(events, records)

    assert len(treatments) == 1
    treatment = treatments[0]
    assert treatment["duration"] == 30.0
    assert treatment["absolute"] == 1.5
    assert treatment["lumipod"] == {"percent": 150}
    assert treatment["identifier"] == "lumipod-ev-2002"


def test_tbr_percent_without_context_degrades_to_percent_only():
    events = [
        _tbr_event(
            2003,
            "2027-01-01 10:00:00",
            unit_or_extends=2,
            rate=150,
            duration_sec=1800,
        )
    ]
    records = [_pump_record("pump-rec-far", "2027-01-01 09:29:00", basal_rate=160.0)]
    treatments = tbr_treatments(events, records)

    assert len(treatments) == 1
    treatment = treatments[0]
    assert treatment["lumipod"] == {"percent": 150}
    assert "absolute" not in treatment
    assert treatment["duration"] == 30.0


def test_tbr_percent_no_pump_records_does_not_crash():
    events = [
        _tbr_event(
            2004,
            "2027-01-01 10:00:00",
            unit_or_extends=2,
            rate=120,
            duration_sec=600,
        )
    ]
    treatments = tbr_treatments(events, [])

    assert len(treatments) == 1
    assert treatments[0]["lumipod"] == {"percent": 120}
    assert "absolute" not in treatments[0]


def test_tbr_111_cancel_emits_separate_end_marker_and_keeps_declared_duration():
    events = [
        _tbr_event(
            2005,
            "2027-01-01 10:00:00",
            unit_or_extends=1,
            rate=160.0,
            duration_sec=3600,
        ),
        _tbr_event(2006, "2027-01-01 10:25:00", code=111),
    ]
    treatments = tbr_treatments(events, [])

    assert len(treatments) == 2
    start, end = treatments
    assert start["duration"] == 60.0
    assert start["date"] == 1798786800000
    assert start["identifier"] == "lumipod-ev-2005"
    assert start["absolute"] == 1.0
    assert "notes" not in start
    assert end == {
        "eventType": "Temp Basal",
        "duration": 0,
        "absolute": 0.0,
        "date": 1798788300000,
        "enteredBy": "lumipod-ns-bridge",
        "identifier": "lumipod-ev-2006",
        "notes": "temp basal cancelled",
    }


def test_tbr_111_cancel_hours_later_leaves_112_duration_unchanged():
    events = [
        _tbr_event(
            2007,
            "2027-01-01 10:00:00",
            unit_or_extends=1,
            rate=160.0,
            duration_sec=3600,
        ),
        _tbr_event(2008, "2027-01-01 14:00:00", code=111),
    ]
    treatments = tbr_treatments(events, [])

    assert len(treatments) == 2
    assert treatments[0]["identifier"] == "lumipod-ev-2007"
    assert treatments[0]["duration"] == 60.0
    assert treatments[1]["identifier"] == "lumipod-ev-2008"
    assert treatments[1]["duration"] == 0
    assert treatments[1]["date"] == 1798801200000


def test_tbr_percent_none_or_missing_rate_is_skipped():
    for include_rate in (False, True):
        event = {
            "event": 112,
            "eventTime": "2027-01-01 10:00:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7201,
            "unitOrExtendsTime": 2,
            "durationOrTotalExtends": 1800,
        }
        if include_rate:
            event["bolusRateOrRawValue"] = None
        warnings = []

        assert tbr_treatments([event], [], warnings=warnings) == []
        assert len(warnings) == 1


def test_tbr_pump_pair_264704_264960():
    records = [
        _pump_record(
            "pump-rec-tbr-begin",
            "2027-01-01 09:00:00",
            basal_rate=240.0,
            event=264704,
        ),
        _pump_record(
            "pump-rec-tbr-end",
            "2027-01-01 09:30:00",
            basal_rate=0.0,
            event=264960,
        ),
    ]
    treatments = tbr_treatments([], records)

    assert len(treatments) == 1
    treatment = treatments[0]
    assert treatment["eventType"] == "Temp Basal"
    assert treatment["duration"] == 30.0
    assert treatment["date"] == 1798783200000
    assert treatment["absolute"] == 1.5
    assert treatment["identifier"] == "lumipod-tbr-pump-rec-tbr-begin"
    assert treatment["enteredBy"] == "lumipod-ns-bridge"


def test_tbr_pump_pair_suppressed_by_112_inside_window():
    events = [
        _tbr_event(
            3001,
            "2027-01-01 09:10:00",
            unit_or_extends=1,
            rate=160.0,
            duration_sec=1800,
        )
    ]
    records = [
        _pump_record(
            "pump-rec-tbr-begin",
            "2027-01-01 09:00:00",
            basal_rate=240.0,
            event=264704,
        ),
        _pump_record(
            "pump-rec-tbr-end",
            "2027-01-01 09:30:00",
            basal_rate=0.0,
            event=264960,
        ),
    ]
    treatments = tbr_treatments(events, records)

    assert [t["identifier"] for t in treatments] == ["lumipod-ev-3001"]
    assert treatments[0]["duration"] == 30.0


def test_tbr_pump_pair_kept_when_112_outside_window():
    events = [
        _tbr_event(
            3002,
            "2027-01-01 09:45:00",
            unit_or_extends=1,
            rate=160.0,
            duration_sec=1800,
        )
    ]
    records = [
        _pump_record(
            "pump-rec-tbr-begin",
            "2027-01-01 09:00:00",
            basal_rate=240.0,
            event=264704,
        ),
        _pump_record(
            "pump-rec-tbr-end",
            "2027-01-01 09:30:00",
            basal_rate=0.0,
            event=264960,
        ),
    ]
    treatments = tbr_treatments(events, records)

    assert [t["identifier"] for t in treatments] == [
        "lumipod-tbr-pump-rec-tbr-begin",
        "lumipod-ev-3002",
    ]


def test_tbr_empty_input():
    assert tbr_treatments([], []) == []


def test_other_treatments_carbs_259():
    events = [
        {
            "event": 259,
            "eventTime": "2027-01-01 10:05:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 4001,
            "carbohydrate": 18.0,
        }
    ]
    assert other_treatments(events) == [
        {
            "eventType": "Carb Correction",
            "carbs": 18.0,
            "date": 1798787100000,
            "enteredBy": "lumipod-ns-bridge",
            "identifier": "lumipod-ev-4001",
        }
    ]


def test_other_treatments_manual_bg_108():
    events = [
        {
            "event": 108,
            "eventTime": "2027-01-01 10:10:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 4002,
            "bloodGlucose": 126.0,
        }
    ]
    assert other_treatments(events) == [
        {
            "eventType": "BG Check",
            "glucose": 126.0,
            "units": "mg/dl",
            "date": 1798787400000,
            "enteredBy": "lumipod-ns-bridge",
            "identifier": "lumipod-ev-4002",
        }
    ]


def test_other_treatments_mixed_sorted_and_ignores_other_events():
    events = [
        {
            "event": 108,
            "eventTime": "2027-01-01 10:10:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 4002,
            "bloodGlucose": 126.0,
        },
        {
            "event": 513,
            "eventTime": "2027-01-01 09:00:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 4003,
            "totalBolusOrBasalId": 1.0,
        },
        {
            "event": 259,
            "eventTime": "2027-01-01 10:05:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 4001,
            "carbohydrate": 18.0,
        },
    ]
    treatments = other_treatments(events)
    assert [t["identifier"] for t in treatments] == [
        "lumipod-ev-4001",
        "lumipod-ev-4002",
    ]


def test_other_treatments_empty_input():
    assert other_treatments([]) == []


def test_other_treatments_skips_missing_or_none_carb_and_bg():
    events = [
        {
            "event": 259,
            "eventTime": "2027-01-01 10:05:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7301,
        },
        {
            "event": 259,
            "eventTime": "2027-01-01 10:06:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7302,
            "carbohydrate": None,
        },
        {
            "event": 108,
            "eventTime": "2027-01-01 10:07:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7303,
        },
        {
            "event": 108,
            "eventTime": "2027-01-01 10:08:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7304,
            "bloodGlucose": None,
        },
        {
            "event": 259,
            "eventTime": "2027-01-01 10:09:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7305,
            "carbohydrate": 18.0,
        },
    ]
    warnings = []

    treatments = other_treatments(events, warnings=warnings)

    assert [t["identifier"] for t in treatments] == ["lumipod-ev-7305"]
    assert treatments[0]["carbs"] == 18.0
    assert len(warnings) == 4


def _devicestatus_record(
    pump_id,
    record_time,
    *,
    capacity=80,
    insulin=120.5,
    basal_rate=160.0,
    bolus_rate=0.0,
    auto_model=1,
    event=0,
):
    return {
        "pumpRecordId": pump_id,
        "recordTime": record_time,
        "recordTimeZone": "Europe/Moscow",
        "dstOffset": 0,
        "remainingCapacity": capacity,
        "remainingInsulin": insulin,
        "basalRate": basal_rate,
        "bolusRate": bolus_rate,
        "autoModel": auto_model,
        "event": event,
    }


def test_devicestatus_uses_newer_record():
    records = [
        _devicestatus_record(
            "pump-rec-later",
            "2027-01-01 10:00:20",
            capacity=50,
            insulin=40.0,
            basal_rate=80.0,
            bolus_rate=16.0,
            auto_model=0,
            event=0,
        ),
        _devicestatus_record(
            "pump-rec-earlier",
            "2027-01-01 10:00:00",
            capacity=80,
            insulin=120.5,
            basal_rate=240.0,
            bolus_rate=0.0,
            auto_model=1,
            event=0,
        ),
    ]
    doc = devicestatus_doc(records)
    assert doc == {
        "device": "Lumipod",
        "created_at": "2027-01-01T07:00:20.000Z",
        "utcOffset": 0,
        "pump": {
            "battery": 50,
            "reservoir": 40.0,
            "clock": 1798786820000,
        },
        "lumipod": {
            "basalRate": 0.5,
            "bolusRate": 0.1,
            "autoMode": False,
            "suspended": False,
        },
    }


def test_devicestatus_picks_newer_regardless_of_order():
    records = [
        _devicestatus_record(
            "pump-rec-new",
            "2027-01-01 10:00:00",
            capacity=80,
            insulin=120.5,
            basal_rate=160.0,
            bolus_rate=160.0,
            auto_model=1,
            event=0,
        ),
        _devicestatus_record(
            "pump-rec-old",
            "2027-01-01 09:50:00",
            capacity=50,
            insulin=40.0,
            basal_rate=80.0,
            bolus_rate=0.0,
            auto_model=0,
            event=0,
        ),
    ]
    doc = devicestatus_doc(records)
    assert doc["pump"]["battery"] == 80
    assert doc["pump"]["reservoir"] == 120.5
    assert doc["pump"]["clock"] == 1798786800000
    assert doc["created_at"] == "2027-01-01T07:00:00.000Z"
    assert doc["lumipod"] == {
        "basalRate": 1.0,
        "bolusRate": 1.0,
        "autoMode": True,
        "suspended": False,
    }


def test_devicestatus_suspended_when_head_event_is_263424():
    records = [
        _devicestatus_record(
            "pump-rec-suspended",
            "2027-01-01 10:00:00",
            event=263424,
        )
    ]
    assert devicestatus_doc(records)["lumipod"]["suspended"] is True


def test_devicestatus_suspended_when_head_event_is_265216():
    records = [
        _devicestatus_record(
            "pump-rec-suspended-2",
            "2027-01-01 10:00:00",
            event=265216,
        )
    ]
    assert devicestatus_doc(records)["lumipod"]["suspended"] is True


def test_devicestatus_empty_input_returns_none():
    assert devicestatus_doc([]) is None


def test_sgv_entries_skips_unparseable_record_and_counts_warning():
    records = [
        {
            "glucose": 120,
            "glucoseIsValid": 1,
            "appTime": "2027-01-01 10:00:00",
            "appTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "frontRecordId": "good",
        },
        {
            "glucose": 130,
            "glucoseIsValid": 1,
            "appTime": "2027-01-01 10:05:00",
            "appTimeZone": "Not/AZone",
            "dstOffset": 0,
            "frontRecordId": "bad",
        },
    ]
    warnings = []

    entries = sgv_entries(records, warnings=warnings)

    assert [entry["identifier"] for entry in entries] == ["lumipod-cgm-good"]
    assert len(warnings) == 1


def test_bolus_treatments_skips_unparseable_record_and_counts_warning():
    events = [
        {
            "event": 513,
            "eventTime": "2027-01-01 10:00:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7001,
            "totalBolusOrBasalId": 2.0,
            "durationOrTotalExtends": 0.0,
            "unitOrExtendsTime": 0,
        },
        {
            "event": 513,
            "eventTime": "2027-01-01 10:05:00",
            "eventTimeZone": "Not/AZone",
            "autoIncrementColumn": 7002,
            "totalBolusOrBasalId": 1.0,
        },
    ]
    warnings = []

    treatments = bolus_treatments(events, warnings=warnings)

    assert [t["identifier"] for t in treatments] == ["lumipod-ev-7001"]
    assert len(warnings) == 1


def test_tbr_treatments_skips_unparseable_events_and_pump_records():
    events = [
        _tbr_event(
            7101,
            "2027-01-01 10:00:00",
            unit_or_extends=1,
            rate=160.0,
            duration_sec=1800,
        ),
        {
            "event": 112,
            "eventTime": "2027-01-01 10:10:00",
            "eventTimeZone": "Not/AZone",
            "autoIncrementColumn": 7102,
            "unitOrExtendsTime": 1,
            "bolusRateOrRawValue": 160.0,
            "durationOrTotalExtends": 1800,
        },
    ]
    records = [
        {
            "pumpRecordId": "pump-bad-tz",
            "recordTime": "2027-01-01 09:50:00",
            "recordTimeZone": "Not/AZone",
            "dstOffset": 0,
            "basalRate": 160.0,
        }
    ]
    warnings = []

    treatments = tbr_treatments(events, records, warnings=warnings)

    assert [t["identifier"] for t in treatments] == ["lumipod-ev-7101"]
    assert len(warnings) == 2


def test_integrated_bolus_skips_unparseable_pump_record():
    records = [
        {
            "pumpRecordId": "pump-bad-tz",
            "recordTime": "2027-01-01 14:00:00",
            "recordTimeZone": "Not/AZone",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-good-start",
            "recordTime": "2027-01-01 14:00:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 160.0,
            "event": 0,
        },
        {
            "pumpRecordId": "pump-good-end",
            "recordTime": "2027-01-01 14:30:00",
            "recordTimeZone": "Europe/Moscow",
            "dstOffset": 0,
            "bolusRate": 0.0,
            "event": 0,
        },
    ]
    warnings = []

    treatments = integrated_bolus_treatments(records, [], warnings=warnings)

    assert [t["identifier"] for t in treatments] == [
        "lumipod-bolus-pump-good-start"
    ]
    assert len(warnings) == 1


def test_other_treatments_skips_unparseable_record_and_counts_warning():
    events = [
        {
            "event": 259,
            "eventTime": "2027-01-01 10:05:00",
            "eventTimeZone": "Europe/Moscow",
            "autoIncrementColumn": 7401,
            "carbohydrate": 18.0,
        },
        {
            "event": 259,
            "eventTime": "2027-01-01 10:06:00",
            "eventTimeZone": "Not/AZone",
            "autoIncrementColumn": 7402,
            "carbohydrate": 12.0,
        },
    ]
    warnings = []

    treatments = other_treatments(events, warnings=warnings)

    assert [t["identifier"] for t in treatments] == ["lumipod-ev-7401"]
    assert len(warnings) == 1


def test_devicestatus_skips_unparseable_records():
    warnings = []
    records = [
        _devicestatus_record("pump-good", "2027-01-01 10:00:00"),
        {
            **_devicestatus_record("pump-bad-tz", "2027-01-01 10:05:00"),
            "recordTimeZone": "Not/AZone",
        },
        {
            "pumpRecordId": "pump-missing-time",
            "recordTimeZone": "Europe/Moscow",
        },
    ]

    doc = devicestatus_doc(records, warnings=warnings)

    assert doc["pump"]["battery"] == 80
    assert doc["pump"]["clock"] == 1798786800000
    assert len(warnings) == 2
