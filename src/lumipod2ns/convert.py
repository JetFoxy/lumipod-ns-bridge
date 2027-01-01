from __future__ import annotations

from datetime import datetime, timezone

from lumipod2ns.timeutil import parse_local_time

_RECORD_ERRORS = (ValueError, KeyError, TypeError)


def _skip(warnings: list[str] | None, context: str, exc: object) -> None:
    if warnings is not None:
        warnings.append(f"{context}: {exc}")


def _iso_z(epoch_ms: int) -> str:
    dt = datetime.fromtimestamp(epoch_ms // 1000, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{epoch_ms % 1000:03d}Z"


def sgv_entries(
    cgm_records: list[dict],
    upload: bool = True,
    *,
    warnings: list[str] | None = None,
) -> list[dict]:
    if not upload:
        return []
    entries: list[dict] = []
    for record in cgm_records:
        try:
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
        except _RECORD_ERRORS as exc:
            _skip(warnings, "cgm record", exc)
    entries.sort(key=lambda entry: entry["date"])
    return entries


def _fmt_u(value: float) -> str:
    return f"{round(value, 3):g}"


def bolus_treatments(
    events: list[dict], *, warnings: list[str] | None = None
) -> list[dict]:
    treatments: list[dict] = []
    for event in events:
        try:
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
        except _RECORD_ERRORS as exc:
            _skip(warnings, "bolus event", exc)
    treatments.sort(key=lambda treatment: treatment["date"])
    return treatments


_TBR_RUN = 112
_TBR_CANCEL = 111
_TBR_BEGIN = 264704
_TBR_END = 264960
_TBR_EVENT_MASK = 0xFFFF00
_TBR_CONTEXT_WINDOW_MS = 30 * 60 * 1000


def _event_time_ms(event: dict) -> int:
    return parse_local_time(
        event["eventTime"],
        event.get("eventTimeZone", ""),
        int(event.get("dstOffset", 0)),
    )


def _pump_time_ms(record: dict) -> int:
    return parse_local_time(
        record["recordTime"],
        record.get("recordTimeZone", ""),
        int(record.get("dstOffset", 0)),
    )


def _percent_value(raw) -> int | float:
    value = float(raw or 0)
    return int(value) if value.is_integer() else value


def _nearest_basal_rate(samples: list[tuple[int, float]], time_ms: int) -> float | None:
    nearest: tuple[int, float] | None = None
    nearest_delta: int | None = None
    for sample_time, rate in samples:
        delta = abs(sample_time - time_ms)
        if delta > _TBR_CONTEXT_WINDOW_MS:
            continue
        if (
            nearest_delta is None
            or delta < nearest_delta
            or (delta == nearest_delta and sample_time < nearest[0])
        ):
            nearest = (sample_time, rate)
            nearest_delta = delta
    return nearest[1] if nearest is not None else None


def tbr_treatments(
    events: list[dict],
    pump_records: list[dict],
    *,
    warnings: list[str] | None = None,
) -> list[dict]:
    pump_times = []
    for record in pump_records:
        try:
            pump_times.append((_pump_time_ms(record), record))
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)

    basal_samples: list[tuple[int, float]] = []
    for time_ms, record in pump_times:
        rate_raw = record.get("basalRate")
        if rate_raw is None:
            continue
        try:
            basal_samples.append((time_ms, float(rate_raw)))
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)
    basal_samples.sort(key=lambda sample: sample[0])

    app_events: list[tuple[int, int, dict]] = []
    for event in events:
        code = event.get("event")
        if code not in (_TBR_RUN, _TBR_CANCEL):
            continue
        try:
            app_events.append((_event_time_ms(event), int(code), event))
        except _RECORD_ERRORS as exc:
            _skip(warnings, "temp basal event", exc)
    app_events.sort(key=lambda item: item[0])

    treatments: list[dict] = []
    pending_percent: list[tuple[int, dict, int | float]] = []
    app_run_times: list[int] = []
    for time_ms, code, event in app_events:
        if code == _TBR_RUN:
            try:
                duration_sec = float(event.get("durationOrTotalExtends") or 0)
                treatment = {
                    "eventType": "Temp Basal",
                    "duration": duration_sec / 60.0,
                    "date": time_ms,
                    "enteredBy": "lumipod-ns-bridge",
                    "identifier": f"lumipod-ev-{event['autoIncrementColumn']}",
                }
                unit = event.get("unitOrExtendsTime")
                raw = event.get("bolusRateOrRawValue")
                if raw is None:
                    raise ValueError("missing bolusRateOrRawValue")
                if unit is not None and int(unit) == 1:
                    treatment["absolute"] = round(float(raw) / 160.0, 3)
                else:
                    percent = _percent_value(raw)
                    treatment["lumipod"] = {"percent": percent}
                    pending_percent.append((time_ms, treatment, percent))
                treatments.append(treatment)
                app_run_times.append(time_ms)
            except _RECORD_ERRORS as exc:
                _skip(warnings, "temp basal event", exc)
        else:
            try:
                treatments.append(
                    {
                        "eventType": "Temp Basal",
                        "duration": 0,
                        "absolute": 0.0,
                        "date": time_ms,
                        "enteredBy": "lumipod-ns-bridge",
                        "identifier": f"lumipod-ev-{event['autoIncrementColumn']}",
                        "notes": "temp basal cancelled",
                    }
                )
            except _RECORD_ERRORS as exc:
                _skip(warnings, "temp basal event", exc)

    for time_ms, treatment, percent in pending_percent:
        context = _nearest_basal_rate(basal_samples, time_ms)
        if context is not None:
            treatment["absolute"] = round(context / 160.0 * percent / 100.0, 3)

    pump_events: list[tuple[int, int, dict]] = []
    for time_ms, record in pump_times:
        try:
            code = int(record.get("event") or 0) & _TBR_EVENT_MASK
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)
            continue
        if code in (_TBR_BEGIN, _TBR_END):
            pump_events.append((time_ms, code, record))
    pump_events.sort(key=lambda item: item[0])

    open_begin: tuple[int, dict] | None = None
    for time_ms, code, record in pump_events:
        if code == _TBR_BEGIN:
            open_begin = (time_ms, record)
            continue
        if open_begin is None:
            continue
        begin_ms, begin_record = open_begin
        open_begin = None
        if time_ms <= begin_ms:
            continue
        if any(begin_ms <= app_time <= time_ms for app_time in app_run_times):
            continue
        try:
            treatment = {
                "eventType": "Temp Basal",
                "duration": (time_ms - begin_ms) / 60000.0,
                "date": begin_ms,
                "enteredBy": "lumipod-ns-bridge",
                "identifier": f"lumipod-tbr-{begin_record['pumpRecordId']}",
            }
            basal_raw = begin_record.get("basalRate")
            if basal_raw is not None:
                treatment["absolute"] = round(float(basal_raw) / 160.0, 3)
            treatments.append(treatment)
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)

    treatments.sort(key=lambda treatment: treatment["date"])
    return treatments


def _is_prime_or_rewind(event: int) -> bool:
    return (int(event or 0) & 0xFFFF00) in (263936, 264192)


def integrated_bolus_treatments(
    pump_records: list[dict],
    event_boluses: list[dict],
    *,
    warnings: list[str] | None = None,
) -> list[dict]:
    if not pump_records:
        return []
    samples: list[tuple[int, float, dict]] = []
    for record in pump_records:
        try:
            rate_raw = record.get("bolusRate")
            rate = float(rate_raw) if rate_raw is not None else 0.0
            time_ms = parse_local_time(
                record["recordTime"],
                record.get("recordTimeZone", ""),
                int(record.get("dstOffset", 0)),
            )
            samples.append((time_ms, rate, record))
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)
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

        try:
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
        except _RECORD_ERRORS as exc:
            _skip(warnings, "integrated bolus run", exc)
    treatments.sort(key=lambda treatment: treatment["date"])
    return treatments


_CARBS_EVENT = 259
_BG_CHECK_EVENT = 108


def other_treatments(
    events: list[dict], *, warnings: list[str] | None = None
) -> list[dict]:
    treatments: list[dict] = []
    for event in events:
        try:
            code = event.get("event")
            if code == _CARBS_EVENT:
                raw = event.get("carbohydrate")
                if raw is None:
                    _skip(warnings, "event", "missing carbohydrate")
                    continue
                treatment = {
                    "eventType": "Carb Correction",
                    "carbs": float(raw),
                }
            elif code == _BG_CHECK_EVENT:
                raw = event.get("bloodGlucose")
                if raw is None:
                    _skip(warnings, "event", "missing bloodGlucose")
                    continue
                treatment = {
                    "eventType": "BG Check",
                    "glucose": float(raw),
                    "units": "mg/dl",
                }
            else:
                continue
            treatment["date"] = _event_time_ms(event)
            treatment["enteredBy"] = "lumipod-ns-bridge"
            treatment["identifier"] = f"lumipod-ev-{event['autoIncrementColumn']}"
            treatments.append(treatment)
        except _RECORD_ERRORS as exc:
            _skip(warnings, "event", exc)
    treatments.sort(key=lambda treatment: treatment["date"])
    return treatments


_SUSPEND_EVENTS = (263424, 265216)


def devicestatus_doc(
    pump_records: list[dict], *, warnings: list[str] | None = None
) -> dict | None:
    if not pump_records:
        return None
    candidates: list[tuple[int, dict]] = []
    for record in pump_records:
        try:
            candidates.append((_pump_time_ms(record), record))
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    for head_time, head in candidates:
        try:
            suspended = (int(head.get("event") or 0) & 0xFFFF00) in _SUSPEND_EVENTS
            return {
                "device": "Lumipod",
                "created_at": _iso_z(head_time),
                "utcOffset": 0,
                "pump": {
                    "battery": head.get("remainingCapacity"),
                    "reservoir": head.get("remainingInsulin"),
                    "clock": head_time,
                },
                "lumipod": {
                    "basalRate": round(float(head.get("basalRate") or 0) / 160.0, 3),
                    "bolusRate": round(float(head.get("bolusRate") or 0) / 160.0, 3),
                    "autoMode": head.get("autoModel") == 1,
                    "suspended": suspended,
                },
            }
        except _RECORD_ERRORS as exc:
            _skip(warnings, "pump record", exc)
    return None
