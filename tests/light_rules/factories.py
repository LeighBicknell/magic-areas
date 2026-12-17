"""Builders and fakes for the light rules tests."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from custom_components.magic_areas.light_control.types import (
    AreaFacts,
    CategorySettings,
    Choice,
    HowManual,
    ManualRecord,
    Presence,
    Situation,
    TrackerChange,
)


def make_facts(**overrides: Any) -> AreaFacts:
    """Build AreaFacts. Defaults: occupied, not sleep, not accent, not dark, no entities."""
    values: dict[str, Any] = {
        "presence": Presence.OCCUPIED,
        "sleep": False,
        "accent": False,
        "dark": False,
        "has_sleep_entity": False,
        "has_accent_entity": False,
        "has_dark_entity": False,
        "extended_time": 5,
    }
    values.update(overrides)
    return AreaFacts(**values)


def make_settings(
    category: str = "overhead_lights", **overrides: Any
) -> CategorySettings:
    """Build CategorySettings.

    Defaults: one light, Choice.OCCUPIED in every situation, no dark-only, no
    arrive-or-clear. `choices` may be a partial mapping; missing situations
    keep the default.
    """
    choices = dict.fromkeys(Situation, Choice.OCCUPIED)
    choices.update(overrides.pop("choices", {}))
    lights = tuple(overrides.pop("lights", (f"light.{category}_1",)))
    values: dict[str, Any] = {
        "category": category,
        "lights": lights,
        "choices": choices,
        "dark_only": False,
        "arrive_or_clear": False,
    }
    values.update(overrides)
    return CategorySettings(**values)


class FakeTracker:
    """Fake of TrackerLike. Records calls and notifies subscribers."""

    def __init__(self, manual: Iterable[str] = ()) -> None:
        """Start with the given manual lights."""
        self.records: dict[str, ManualRecord] = {
            entity_id: ManualRecord(since=datetime.now(UTC), how=HowManual.MARKED)
            for entity_id in manual
        }
        self.calls: list[tuple[str, Any]] = []
        self._subscribers: list[Callable[[TrackerChange], None]] = []

    def is_manual(self, entity_id: str) -> bool:
        """Return True if the light is manual."""
        return entity_id in self.records

    def mark(
        self,
        lights: Iterable[str],
        how: HowManual,
        since: datetime | None = None,
    ) -> frozenset[str]:
        """Mark lights as manual like LightTracker. Return the lights that changed.

        A light that is already manual keeps its first record, unless the old
        record was MARKED and `how` is not.
        """
        lights = tuple(lights)
        self.calls.append(("mark", (lights, how, since)))
        changed_set: set[str] = set()
        for light in lights:
            old = self.records.get(light)
            if old is not None and not (
                old.how is HowManual.MARKED and how is not HowManual.MARKED
            ):
                continue
            self.records[light] = ManualRecord(
                since=since or datetime.now(UTC), how=how
            )
            changed_set.add(light)
        changed = frozenset(changed_set)
        if changed:
            self._notify(TrackerChange("marked", changed))
        return changed

    def clear(self, lights: Iterable[str]) -> frozenset[str]:
        """Clear manual lights. Return the lights that changed."""
        lights = tuple(lights)
        self.calls.append(("clear", lights))
        changed = frozenset(light for light in lights if light in self.records)
        for light in changed:
            del self.records[light]
        if changed:
            self._notify(TrackerChange("cleared", changed))
        return changed

    def subscribe(
        self, callback: Callable[[TrackerChange], None]
    ) -> Callable[[], None]:
        """Subscribe to changes. Return the unsubscribe function."""
        self.calls.append(("subscribe", None))
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return unsubscribe

    @property
    def subscriber_count(self) -> int:
        """Return the number of active subscribers."""
        return len(self._subscribers)

    def _notify(self, change: TrackerChange) -> None:
        for callback in list(self._subscribers):
            callback(change)


class FakeApplier:
    """Fake of RulesApplier. Records apply_rules calls."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[bool] = []  # the refresh_held value of each call

    def apply_rules(self, *, refresh_held: bool = False) -> None:
        """Record the call."""
        self.calls.append(refresh_held)

    @property
    def call_count(self) -> int:
        """Return the number of calls."""
        return len(self.calls)
