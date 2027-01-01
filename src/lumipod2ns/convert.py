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


def _fmt_u(value: float) -> str:
    return f"{round(value, 3):g}"


def bolus_treatments(events: list[dict]) -> list[dict]:
    treatments: list[dict] = []
    for event in events:
        if event.get("event") != 513:
            continue
        total = float(event.get("totalBolusOrBasalId") or 0)
        extended = float(event.get("durationOrTotalExtends") or 0)
        duration_sec = event.get("unitOrExtendsTime") or 0
        date = parse_local_time(
            event["eventTime"],
            event.get("eventTimeZone", ""),
            int(event.get("dstOffset", 0)),
        )
        treatment = {
            "eventType": "Correction Bolus",
            "insulin": total,
            "date": date,
            "enteredBy": "lumipod-ns-bridge",
            "identifier": f"lumipod-ev-{event['autoIncrementColumn']}",
            "notes": (
                f"extended={_fmt_u(extended)}U "
                f"immediate={_fmt_u(total - extended)}U"
            ),
        }
        if extended > 0 and duration_sec > 0:
            treatment["duration"] = duration_sec / 60
        treatments.append(treatment)
    treatments.sort(key=lambda treatment: treatment["date"])
    return treatments


def _is_prime_or_rewind(event: int) -> bool:
    return (int(event or 0) & 0xFFFF00) in (263936, 264192)


def integrated_bolus_treatments(
    pump_records: list[dict], event_boluses: list[dict]
) -> list[dict]:
    if not pump_records:
        return []
    samples: list[tuple[int, float, dict]] = []
    for record in pump_records:
        rate_raw = record.get("bolusRate")
        rate = float(rate_raw) if rate_raw is not None else 0.0
        time_ms = parse_local_time(
            record["recordTime"],
            record.get("recordTimeZone", ""),
            int(record.get("dstOffset", 0)),
        )
        samples.append((time_ms, rate, record))
    samples.sort(key=lambda sample: sample[0])

    windows = [
        (bolus["date"] - 120_000, bolus["date"] + 120_000)
        for bolus in event_boluses
        if "date" in bolus
    ]

    treatments: list[dict] = []
    count = len(samples)
    index = 0
    while index < count:
        if samples[index][1] <= 0:
            index += 1
            continue
        start = index
        while index + 1 < count and samples[index + 1][1] > 0:
            index += 1
        end = index
        index += 1

        opening_record = samples[start][2]
        if _is_prime_or_rewind(opening_record.get("event", 0)):
            continue

        run_start = samples[start][0]
        if end + 1 < count:
            run_end = samples[end + 1][0]
        else:
            run_end = samples[end][0]
        if any(run_start <= w_end and run_end >= w_start for w_start, w_end in windows):
            continue

        dose = 0.0
        for position in range(start, end + 1):
            if position + 1 >= count:
                continue
            time_ms, rate, _ = samples[position]
            delta_ms = samples[position + 1][0] - time_ms
            if delta_ms <= 0:
                continue
            dose += rate / 160.0 * delta_ms / 3_600_000

        if dose > 35 or dose <= 0:
            continue

        treatments.append(
            {
                "eventType": "Correction Bolus",
                "insulin": round(dose, 3),
                "date": run_start,
                "enteredBy": "lumipod-ns-bridge",
                "identifier": f"lumipod-bolus-{opening_record['pumpRecordId']}",
            }
        )
    treatments.sort(key=lambda treatment: treatment["date"])
    return treatments
