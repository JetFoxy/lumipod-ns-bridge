from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Iterable, Iterator

MAX_SEEN_TREATMENT_IDS = 5000
DEFAULT_FRONT_RECORD_CAP = 10000
_MIN_FRONT_RECORD_CAP = 2000
_FRONT_RECORDS_PER_DAY = 720

logger = logging.getLogger(__name__)


def front_record_cap(backfill_days: int) -> int:
    return max(_MIN_FRONT_RECORD_CAP, int(backfill_days) * _FRONT_RECORDS_PER_DAY)


def _now_ms() -> int:
    return int(time.time() * 1000)


class _OrderedIdSet(set):
    def __init__(
        self, iterable: Iterable[str] = (), max_size: int | None = None
    ) -> None:
        super().__init__()
        self._order: deque[str] = deque()
        self._max_size = max_size
        self.update(iterable)

    def __iter__(self) -> Iterator[str]:
        return iter(self._order)

    def __len__(self) -> int:
        return len(self._order)

    def add(self, item: str) -> None:
        if item in self:
            return
        super().add(item)
        self._order.append(item)
        self._trim()

    def update(self, *iterables: Iterable[str]) -> None:
        for iterable in iterables:
            for item in iterable:
                self.add(item)

    def discard(self, item: str) -> None:
        if item in self:
            super().discard(item)
            self._order.remove(item)

    def remove(self, item: str) -> None:
        if item not in self:
            raise KeyError(item)
        super().remove(item)
        self._order.remove(item)

    def clear(self) -> None:
        super().clear()
        self._order.clear()

    def pop(self) -> str:
        if not self._order:
            raise KeyError("pop from an empty set")
        item = self._order.pop()
        super().discard(item)
        return item

    def copy(self) -> "_OrderedIdSet":
        return _OrderedIdSet(self._order, self._max_size)

    def __ior__(self, other: Iterable[str]) -> "_OrderedIdSet":
        self.update(other)
        return self

    def ordered(self) -> list[str]:
        return list(self._order)

    def _trim(self) -> None:
        if self._max_size is None:
            return
        while len(self._order) > self._max_size:
            oldest = self._order.popleft()
            super().discard(oldest)


class BridgeState:
    def __init__(
        self,
        seen_treatment_ids: Iterable[str] | None = None,
        seen_front_record_ids: Iterable[str] | None = None,
        first_run_epoch_ms: int = 0,
        token: str | None = None,
        front_record_cap: int = DEFAULT_FRONT_RECORD_CAP,
    ) -> None:
        treatment_ids = () if seen_treatment_ids is None else seen_treatment_ids
        self.seen_treatment_ids: set[str] = _OrderedIdSet(
            treatment_ids, MAX_SEEN_TREATMENT_IDS
        )
        self._front_record_cap = max(1, int(front_record_cap))
        front_ids = (
            [] if seen_front_record_ids is None else list(seen_front_record_ids)
        )
        if len(front_ids) > self._front_record_cap:
            front_ids = front_ids[-self._front_record_cap :]
        self.seen_front_record_ids: list[str] = front_ids
        self.first_run_epoch_ms = int(first_run_epoch_ms)
        self.token = token
        self._fresh = self.first_run_epoch_ms <= 0

    @classmethod
    def _fresh_state(
        cls, now_ms: int | None, front_record_cap: int
    ) -> "BridgeState":
        state = cls(
            first_run_epoch_ms=now_ms if now_ms is not None else _now_ms(),
            front_record_cap=front_record_cap,
        )
        state._fresh = True
        return state

    @classmethod
    def load(
        cls,
        path: str,
        now_ms: int | None = None,
        front_record_cap: int = DEFAULT_FRONT_RECORD_CAP,
    ) -> "BridgeState":
        try:
            text = Path(path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls._fresh_state(now_ms, front_record_cap)
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning(
                "state file %s is unreadable (%s); starting fresh", path, exc
            )
            return cls._fresh_state(now_ms, front_record_cap)
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("state file must contain a JSON object")
            first_run = int(data.get("first_run_epoch_ms") or 0)
            if first_run <= 0:
                first_run = now_ms if now_ms is not None else _now_ms()
            state = cls(
                seen_treatment_ids=data.get("seen_treatment_ids") or (),
                seen_front_record_ids=data.get("seen_front_record_ids") or (),
                first_run_epoch_ms=first_run,
                token=data.get("token"),
                front_record_cap=front_record_cap,
            )
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            logger.warning(
                "state file %s is corrupt (%s); starting fresh", path, exc
            )
            return cls._fresh_state(now_ms, front_record_cap)
        state._fresh = False
        return state

    def _ordered_treatment_ids(self) -> list[str]:
        ids = self.seen_treatment_ids
        if isinstance(ids, _OrderedIdSet):
            return ids.ordered()
        return list(ids)

    def _enforce_caps(self) -> list[str]:
        if not isinstance(self.seen_treatment_ids, _OrderedIdSet):
            ordered = list(self.seen_treatment_ids)
            if len(ordered) > MAX_SEEN_TREATMENT_IDS:
                ordered = ordered[-MAX_SEEN_TREATMENT_IDS:]
            self.seen_treatment_ids = _OrderedIdSet(
                ordered, MAX_SEEN_TREATMENT_IDS
            )
        ordered = self._ordered_treatment_ids()
        if len(ordered) > MAX_SEEN_TREATMENT_IDS:
            ordered = ordered[-MAX_SEEN_TREATMENT_IDS:]
            self.seen_treatment_ids = _OrderedIdSet(
                ordered, MAX_SEEN_TREATMENT_IDS
            )
        if len(self.seen_front_record_ids) > self._front_record_cap:
            del self.seen_front_record_ids[: -self._front_record_cap]
        return ordered

    def save(self, path: str) -> None:
        ordered_treatments = self._enforce_caps()
        payload = {
            "seen_treatment_ids": ordered_treatments,
            "seen_front_record_ids": list(self.seen_front_record_ids),
            "first_run_epoch_ms": int(self.first_run_epoch_ms),
            "token": self.token,
        }
        target = Path(path)
        directory = target.parent
        directory.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(directory)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
