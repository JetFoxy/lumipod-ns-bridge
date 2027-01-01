import json
from pathlib import Path

from lumipod2ns.convert import sgv_entries

FIXTURE = Path(__file__).parent / "fixtures" / "cgm_records.json"


def load_records():
    return json.loads(FIXTURE.read_text())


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
