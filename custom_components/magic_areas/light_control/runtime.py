"""Runtime objects shared by the light rules components."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from .types import HowManual, TrackerChange

if TYPE_CHECKING:
    from ..light import AreaLightGroup
    from .commands import AreaCommandTracker
    from .tracker import LightTracker


class RulesApplier(Protocol):
    """Something that can apply the rules now (the Coordinator)."""

    def apply_rules(self, *, refresh_held: bool = False) -> None:
        """Apply the rules to the area."""


class TrackerLike(Protocol):
    """The part of the light tracker that the manual switches use."""

    def is_manual(self, entity_id: str) -> bool:
        """Return True if the light is manual."""

    def mark(
        self,
        lights: Iterable[str],
        how: HowManual,
        since: datetime | None = None,
    ) -> frozenset[str]:
        """Mark lights as manual. Return the lights that changed."""

    def clear(self, lights: Iterable[str]) -> frozenset[str]:
        """Clear manual lights. Return the lights that changed."""

    def subscribe(
        self, callback: Callable[[TrackerChange], None]
    ) -> Callable[[], None]:
        """Subscribe to changes. Return the unsubscribe function."""


@dataclass
class AreaLightRuntime:
    """Runtime objects of one non-meta area, stored under DATA_LIGHT_RUNTIME."""

    commands: AreaCommandTracker
    tracker: LightTracker
    groups: dict[str, AreaLightGroup] = field(default_factory=dict)
    all_group: AreaLightGroup | None = None
    coordinator: RulesApplier | None = None  # set by the Coordinator after setup
