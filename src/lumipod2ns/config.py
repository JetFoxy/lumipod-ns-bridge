from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

ENV_PREFIX = "LUMIPOD2NS_"
TOML_SECTION = "lumipod2ns"
DEFAULT_CONFIG_FILE = "config.toml"

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


@dataclass
class Config:
    lumipod_username: str = ""
    lumipod_password: str = field(default="", repr=False)
    ns_url: str = ""
    ns_secret: str = field(default="", repr=False)
    poll_interval_sec: int = 300
    backfill_days: int = 14
    upload_glucose: bool = True
    state_path: str = "state.json"


def _to_bool(raw: object, name: str) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in _TRUE_VALUES:
            return True
        if text in _FALSE_VALUES:
            return False
    raise ValueError(f"{name}: expected boolean, got {raw!r}")


def _to_int(raw: object, name: str) -> int:
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ValueError(f"{name}: expected integer, got {raw!r}")
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: expected integer, got {raw!r}") from None


def _to_str(raw: object, name: str) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{name}: expected string, got {raw!r}")
    return raw


_CONVERTERS = {
    "lumipod_username": _to_str,
    "lumipod_password": _to_str,
    "ns_url": _to_str,
    "ns_secret": _to_str,
    "poll_interval_sec": _to_int,
    "backfill_days": _to_int,
    "upload_glucose": _to_bool,
    "state_path": _to_str,
}


def load_config(path: str | None = None) -> Config:
    values: dict[str, object] = {}

    toml_path = Path(path) if path is not None else Path(DEFAULT_CONFIG_FILE)
    if path is not None or toml_path.exists():
        with toml_path.open("rb") as fh:
            data = tomllib.load(fh)
        section = data.get(TOML_SECTION, {})
        if not isinstance(section, dict):
            raise ValueError(f"[{TOML_SECTION}] must be a TOML table")
        values.update(section)

    for f in fields(Config):
        env_name = ENV_PREFIX + f.name.upper()
        if env_name in os.environ:
            values[f.name] = os.environ[env_name]

    kwargs = {}
    for f in fields(Config):
        if f.name in values:
            kwargs[f.name] = _CONVERTERS[f.name](values[f.name], f.name)

    cfg = Config(**kwargs)
    if not cfg.lumipod_password:
        raise ValueError(
            "lumipod_password is required (set in TOML or LUMIPOD2NS_LUMIPOD_PASSWORD)"
        )
    return cfg
