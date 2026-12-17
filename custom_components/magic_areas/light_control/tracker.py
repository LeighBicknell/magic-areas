"""The per-light manual store."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
import logging
from typing import Any

from homeassistant.util import dt as dt_util

from .types import HowManual, ManualRecord, TrackerChange

_LOGGER = logging.getLogger(__name__)


def records_to_attr(records: Mapping[str, ManualRecord]) -> dict[str, dict[str, str]]:
    """Return the `manual_lights` attribute value for the records."""
    return {
        entity_id: {"since": record.since.isoformat(), "how": record.how.value}
        for entity_id, record in records.items()
    }


def records_from_attr(value: Any) -> dict[str, ManualRecord]:
    """Read records from a `manual_lights` attribute value.

    Entries that are malformed are dropped with a warning.
    """
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        _LOGGER.warning("Ignoring malformed manual_lights value: %r", value)
        return {}

    records: dict[str, ManualRecord] = {}
    for entity_id, item in value.items():
        record = _record_from_item(item)
        if not isinstance(entity_id, str) or record is None:
            _LOGGER.warning("Dropping malformed manual_lights entry: %r", entity_id)
            continue
        records[entity_id] = record
    return records


def _record_from_item(item: Any) -> ManualRecord | None:
    """Return a record from one stored item, or None if it is invalid."""
    if not isinstance(item, Mapping):
        return None
    since = item.get("since")
    how = item.get("how")
    if not isinstance(since, str) or not isinstance(how, str):
        return None
    try:
        how_value = HowManual(how)
        parsed = dt_util.parse_datetime(since)
    except ValueError:
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return ManualRecord(since=parsed, how=how_value)


class LightTracker:
    """Which lights of an area are manual, and since when and how."""

    def __init__(self, now: Callable[[], datetime] = dt_util.utcnow) -> None:
        """Initialise an empty tracker."""
        self._now = now
        self._records: dict[str, ManualRecord] = {}
        self._subscribers: list[Callable[[TrackerChange], None]] = []

    def is_manual(self, entity_id: str) -> bool:
        """Return True if the light is manual."""
        return entity_id in self._records

    def get(self, entity_id: str) -> ManualRecord | None:
        """Return the record of a light, if it is manual."""
        return self._records.get(entity_id)

    def snapshot(self) -> dict[str, ManualRecord]:
        """Return a copy of all records."""
        return dict(self._records)

    def mark(
        self,
        lights: Iterable[str],
        how: HowManual,
        since: datetime | None = None,
    ) -> frozenset[str]:
        """Mark lights as manual. Return the lights that changed.

        A light that is already manual keeps its first record, unless the old
        record was MARKED and `how` is not.
        """
        changed: set[str] = set()
        for entity_id in lights:
            old = self._records.get(entity_id)
            if old is not None and not (
                old.how is HowManual.MARKED and how is not HowManual.MARKED
            ):
                continue
            self._records[entity_id] = ManualRecord(
                since=since if since is not None else self._now(), how=how
            )
            changed.add(entity_id)
        return self._finish("marked", changed)

    def clear(self, lights: Iterable[str]) -> frozenset[str]:
        """Clear manual lights. Return the lights that changed."""
        changed = {
            entity_id for entity_id in lights if self._records.pop(entity_id, None)
        }
        return self._finish("cleared", changed)

    def clear_all(self) -> frozenset[str]:
        """Clear all manual lights. Return the lights that were manual."""
        changed = set(self._records)
        self._records.clear()
        return self._finish("cleared", changed)

    def restore(self, records: Mapping[str, ManualRecord]) -> None:
        """Add restored records. Existing records are kept."""
        changed = {entity_id for entity_id in records if entity_id not in self._records}
        for entity_id in changed:
            self._records[entity_id] = records[entity_id]
        self._finish("restored", changed)

    def forget_except(self, keep: Iterable[str]) -> None:
        """Drop lights that are not in `keep`, such as unconfigured lights."""
        keep_set = set(keep)
        self.clear(
            [entity_id for entity_id in self._records if entity_id not in keep_set]
        )

    def subscribe(
        self, callback: Callable[[TrackerChange], None]
    ) -> Callable[[], None]:
        """Subscribe to changes. Return the unsubscribe function."""
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return unsubscribe

    def _finish(self, kind: str, changed: set[str]) -> frozenset[str]:
        """Notify subscribers if anything changed and return the changed set."""
        result = frozenset(changed)
        if result:
            change = TrackerChange(kind, result)  # type: ignore[arg-type]
            for callback in list(self._subscribers):
                callback(change)
        return result
