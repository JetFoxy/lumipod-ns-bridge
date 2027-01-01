from __future__ import annotations

import os
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _zone_from_name(name: str) -> ZoneInfo | None:
    candidate = name.lstrip(":")
    if not candidate:
        return None
    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _zoneinfo_name_from_localtime() -> str | None:
    try:
        resolved = Path("/etc/localtime").resolve()
    except OSError:
        return None
    parts = resolved.parts
    if "zoneinfo" not in parts:
        return None
    index = parts.index("zoneinfo")
    name = "/".join(parts[index + 1 :])
    return name or None


def local_timezone() -> tzinfo:
    tz_env = os.environ.get("TZ")
    if tz_env:
        zone = _zone_from_name(tz_env)
        if zone is not None:
            return zone
    name = _zoneinfo_name_from_localtime()
    if name:
        zone = _zone_from_name(name)
        if zone is not None:
            return zone
    return datetime.now().astimezone().tzinfo or timezone.utc


def local_zone_name() -> str:
    tz_env = os.environ.get("TZ")
    if tz_env:
        candidate = tz_env.lstrip(":")
        if _zone_from_name(candidate) is not None:
            return candidate
    name = _zoneinfo_name_from_localtime()
    if name and _zone_from_name(name) is not None:
        return name
    return "UTC"


def current_dst_offset_sec() -> int:
    now = datetime.now(local_timezone())
    dst = now.dst()
    return int(dst.total_seconds()) if dst is not None else 0


def parse_local_time(s: str, tz_name: str, dst_offset_sec: int) -> int:
    naive = datetime.strptime(s, _TIME_FORMAT)
    if tz_name:
        zone = _zone_from_name(tz_name)
        if zone is None:
            raise ValueError(f"unknown timezone: {tz_name!r}")
    else:
        local = local_timezone()
        if not isinstance(local, ZoneInfo):
            chosen = naive.replace(tzinfo=local)
            return int(round(chosen.timestamp() * 1000))
        zone = local

    candidates: list[datetime] = []
    for fold in (0, 1):
        aware = naive.replace(tzinfo=zone, fold=fold)
        roundtrip = aware.astimezone(timezone.utc).astimezone(zone)
        if roundtrip.replace(tzinfo=None) != naive:
            continue
        candidates.append(aware)

    if not candidates:
        raise ValueError(f"{s!r} does not exist in {zone.key}")

    offsets = [int(candidate.utcoffset().total_seconds()) for candidate in candidates]
    if len(set(offsets)) == 1:
        chosen = candidates[0]
    else:
        standard_offset = min(offsets)
        matching = [
            candidate
            for candidate, offset in zip(candidates, offsets)
            if offset - standard_offset == dst_offset_sec
        ]
        if len(matching) != 1:
            raise ValueError(
                f"cannot disambiguate {s!r} in {zone.key} with dstOffset={dst_offset_sec}"
            )
        chosen = matching[0]
    return int(round(chosen.timestamp() * 1000))
