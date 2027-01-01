from __future__ import annotations

import argparse
import json
import logging
import time
from typing import Protocol

from lumipod2ns.config import Config, load_config
from lumipod2ns.convert import (
    bolus_treatments,
    devicestatus_doc,
    integrated_bolus_treatments,
    other_treatments,
    sgv_entries,
    tbr_treatments,
)
from lumipod2ns.lumipod_client import LumipodClient
from lumipod2ns.ns_client import NsClient, NsError
from lumipod2ns.state import BridgeState, front_record_cap

DAY_MS = 86_400_000
MAX_BACKOFF_SEC = 600

logger = logging.getLogger(__name__)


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


def _collect(
    cfg: Config,
    state: BridgeState,
    lumi: LumipodClient,
    now_ms: int | None,
) -> tuple[list[dict], list[dict], dict | None, list[str], list[str]]:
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

    warnings: list[str] = []
    new_entries: list[dict] = []
    new_front_ids: list[str] = []
    if cfg.upload_glucose:
        seen_front = set(state.seen_front_record_ids)
        for entry in sgv_entries(cgm_records, upload=True, warnings=warnings):
            if entry["date"] < cutoff_ms:
                continue
            front_id = entry["identifier"].removeprefix("lumipod-cgm-")
            if front_id in seen_front:
                continue
            seen_front.add(front_id)
            new_entries.append(entry)
            new_front_ids.append(front_id)

    event_boluses = bolus_treatments(event_records, warnings=warnings)
    candidates = [
        *event_boluses,
        *integrated_bolus_treatments(
            pump_records, event_boluses, warnings=warnings
        ),
        *tbr_treatments(event_records, pump_records, warnings=warnings),
        *other_treatments(event_records, warnings=warnings),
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

    ds_doc = devicestatus_doc(pump_records, warnings=warnings)
    if ds_doc is not None and ds_doc["pump"]["clock"] < cutoff_ms:
        ds_doc = None

    if warnings:
        logger.warning("skipped %d unparseable vendor records", len(warnings))

    return new_entries, new_treatments, ds_doc, new_front_ids, new_treatment_ids


def poll_once(
    cfg: Config,
    state: BridgeState,
    lumi: LumipodClient,
    ns: NsLike,
    now_ms: int | None = None,
) -> dict:
    (
        new_entries,
        new_treatments,
        ds_doc,
        new_front_ids,
        new_treatment_ids,
    ) = _collect(cfg, state, lumi, now_ms)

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


def _dry_run_docs(
    cfg: Config,
    state: BridgeState,
    lumi: LumipodClient,
    now_ms: int | None = None,
) -> list[dict]:
    new_entries, new_treatments, ds_doc, _, _ = _collect(cfg, state, lumi, now_ms)
    docs = [*new_entries, *new_treatments]
    if ds_doc is not None:
        docs.append(ds_doc)
    return docs


def _is_unauthorized(exc: NsError) -> bool:
    if getattr(exc, "status", None) == 401:
        return True
    return "HTTP 401" in str(exc)


def _force_reauth(ns) -> None:
    if hasattr(ns, "mode"):
        try:
            ns.mode = None
        except (AttributeError, TypeError):
            pass
    ns.detect_auth()


def poll_with_reauth(
    cfg: Config,
    state: BridgeState,
    lumi: LumipodClient,
    ns,
    now_ms: int | None = None,
) -> dict:
    try:
        return poll_once(cfg, state, lumi, ns, now_ms=now_ms)
    except NsError as exc:
        if not _is_unauthorized(exc) or not hasattr(ns, "detect_auth"):
            raise
        _force_reauth(ns)
        return poll_once(cfg, state, lumi, ns, now_ms=now_ms)


def _startup(cfg: Config, state: BridgeState, ns) -> str:
    mode = ns.detect_auth()
    logger.info("Nightscout auth mode detected: %s", mode)
    if state._fresh:
        identifiers = ns.fetch_treatment_identifiers()
        for identifier in identifiers:
            state.seen_treatment_ids.add(identifier)
        logger.info(
            "startup reconciliation seeded %d treatment identifiers",
            len(identifiers),
        )
    return mode


def _daemon_loop(
    cfg: Config,
    state: BridgeState,
    lumi: LumipodClient,
    ns,
    *,
    on_startup,
    sleep=time.sleep,
    now_fn=_now_ms,
    max_iterations: int | None = None,
) -> None:
    base_interval = cfg.poll_interval_sec if cfg.poll_interval_sec > 0 else 1
    backoff = base_interval
    started = False
    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        try:
            if not started:
                on_startup()
                started = True
            result = poll_with_reauth(cfg, state, lumi, ns, now_ms=now_fn())
            logger.info(
                "poll ok: sgv=%s treatments=%s devicestatus=%s",
                result["sgv"],
                result["treatments"],
                result["devicestatus"],
            )
            backoff = base_interval
            delay = base_interval
        except Exception as exc:
            logger.error("poll failed: %s", exc)
            delay = backoff
            backoff = min(backoff * 2, MAX_BACKOFF_SEC)
        sleep(delay)
        iterations += 1


def _make_lumipod(cfg: Config) -> LumipodClient:
    return LumipodClient(cfg.lumipod_username, cfg.lumipod_password)


def _make_ns(cfg: Config) -> NsClient:
    return NsClient(cfg.ns_url, cfg.ns_secret)


def _load_state(cfg: Config) -> BridgeState:
    return BridgeState.load(
        cfg.state_path, front_record_cap=front_record_cap(cfg.backfill_days)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lumipod2ns",
        description="Forward Lumipod vendor-cloud data to Nightscout",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="path to TOML config file (default: ./config.toml if it exists, else env only)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="run one poll and exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="convert and print JSON lines without posting to Nightscout",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logger.setLevel(logging.INFO)

    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        logger.error(
            "failed to load config %s: %s", args.config or "config.toml", exc
        )
        return 1

    state = _load_state(cfg)
    lumi = _make_lumipod(cfg)

    if args.dry_run:
        try:
            docs = _dry_run_docs(cfg, state, lumi, now_ms=_now_ms())
        except Exception as exc:
            logger.error("dry-run poll failed: %s", exc)
            return 1
        for doc in docs:
            print(json.dumps(doc, ensure_ascii=False), flush=True)
        return 0

    ns = _make_ns(cfg)

    if args.once:
        try:
            _startup(cfg, state, ns)
            poll_with_reauth(cfg, state, lumi, ns)
        except Exception as exc:
            logger.error("poll failed: %s", exc)
            return 1
        return 0

    _daemon_loop(cfg, state, lumi, ns, on_startup=lambda: _startup(cfg, state, ns))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
