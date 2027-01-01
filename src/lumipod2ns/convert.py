from __future__ import annotations

from datetime import datetime, timezone

from lumipod2ns.timeutil import parse_local_time


def _iso_z(epoch_ms: int) -> str:
    dt = datetime.fromtimestamp(epoch_ms // 1000, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{epoch_ms % 1000:03d}Z"


def sgv_entries(cgm_records: list[dict], upload: bool = True) -> list[dict]:
    if not upload:
        return []
    entries: list[dict] = []
    for record in cgm_records:
        if record.get("glucoseIsValid") != 1:
            continue
        glucose = record.get("glucose")
        if glucose is None or not (0 < glucose <= 1000):
            continue
        date = parse_local_time(
            record["appTime"],
            record.get("appTimeZone", ""),
            int(record.get("dstOffset", 0)),
        )
        entries.append(
            {
                "type": "sgv",
                "sgv": int(glucose),
                "date": date,
                "dateString": _iso_z(date),
                "device": "Lumipod",
                "app": "lumipod-ns-bridge",
                "identifier": f"lumipod-cgm-{record['frontRecordId']}",
            }
        )
    entries.sort(key=lambda entry: entry["date"])
    return entries
