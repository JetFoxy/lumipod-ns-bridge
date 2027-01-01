from __future__ import annotations

import time
from typing import Protocol

from lumipod2ns.config import Config
from lumipod2ns.convert import (
    bolus_treatments,
    devicestatus_doc,
    integrated_bolus_treatments,
    other_treatments,
    sgv_entries,
    tbr_treatments,
)
from lumipod2ns.lumipod_client import LumipodClient
from lumipod2ns.state import BridgeState

DAY_MS = 86_400_000


class NsLike(Protocol):
    def post_entries(self, docs: list[dict]) -> None: ...

    def post_treatments(self, docs: list[dict]) -> None: ...

    def post_devicestatus(self, doc: dict) -> None: ...


def _now_ms() -> int:
    return int(time.time() * 1000)


def _anchor_first_run(state: BridgeState, now_ms: int | None) -> None:
    if state._fresh or state.first_run_epoch_ms <= 0:
        if now_ms is not None:
            state.first_run_epoch_ms = now_ms
        elif state.first_run_epoch_ms <= 0:
            state.first_run_epoch_ms = _now_ms()
        state._fresh = False


def _seed_token(state: BridgeState, lumi: LumipodClient) -> None:
    if not state.token:
        return
    if getattr(lumi, "token", None):
        return
    try:
        lumi.token = state.token
    except (AttributeError, TypeError):
        pass


def poll_once(
    cfg: Config,
    state: BridgeState,
    lumi: LumipodClient,
    ns: NsLike,
    now_ms: int | None = None,
) -> dict:
    _seed_token(state, lumi)
    data = lumi.get_pump_cgm_data()
    token = getattr(lumi, "token", None)
    if isinstance(token, str) and token:
        state.token = token

    _anchor_first_run(state, now_ms)
    cutoff_ms = state.first_run_epoch_ms - cfg.backfill_days * DAY_MS

    cgm_records = data.get("cgmRecords") or []
    event_records = data.get("eventRecords") or []
    pump_records = data.get("pumpRecords") or []

    new_entries: list[dict] = []
    new_front_ids: list[str] = []
    if cfg.upload_glucose:
        seen_front = set(state.seen_front_record_ids)
        for entry in sgv_entries(cgm_records, upload=True):
            if entry["date"] < cutoff_ms:
                continue
            front_id = entry["identifier"].removeprefix("lumipod-cgm-")
            if front_id in seen_front:
                continue
            seen_front.add(front_id)
            new_entries.append(entry)
            new_front_ids.append(front_id)

    event_boluses = bolus_treatments(event_records)
    candidates = [
        *event_boluses,
        *integrated_bolus_treatments(pump_records, event_boluses),
        *tbr_treatments(event_records, pump_records),
        *other_treatments(event_records),
    ]
    candidates.sort(key=lambda treatment: treatment["date"])
    new_treatments: list[dict] = []
    new_treatment_ids: list[str] = []
    seen_treatments = set(state.seen_treatment_ids)
    for treatment in candidates:
        if treatment["date"] < cutoff_ms:
            continue
        identifier = treatment["identifier"]
        if identifier in seen_treatments:
            continue
        seen_treatments.add(identifier)
        new_treatments.append(treatment)
        new_treatment_ids.append(identifier)

    ds_doc = devicestatus_doc(pump_records)
    if ds_doc is not None and ds_doc["pump"]["clock"] < cutoff_ms:
        ds_doc = None

    if new_entries:
        ns.post_entries(new_entries)
    if new_treatments:
        ns.post_treatments(new_treatments)
    devicestatus_sent = 0
    if ds_doc is not None:
        ns.post_devicestatus(ds_doc)
        devicestatus_sent = 1

    state.seen_front_record_ids.extend(new_front_ids)
    for identifier in new_treatment_ids:
        state.seen_treatment_ids.add(identifier)
    state.save(cfg.state_path)

    return {
        "sgv": len(new_entries),
        "treatments": len(new_treatments),
        "devicestatus": devicestatus_sent,
    }
