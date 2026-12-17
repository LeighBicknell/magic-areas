"""Shared types for the light rules feature."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal


class Presence(StrEnum):
    """How present people are in the area."""

    CLEAR = "clear"
    OCCUPIED = "occupied"
    EXTENDED = "extended"


class Situation(StrEnum):
    """The situation an area is in, apart from presence."""

    NORMAL = "normal"
    SLEEP = "sleep"
    ACCENT = "accent"
    BOTH = "both"


class Choice(StrEnum):
    """What a category does in a situation."""

    OFF = "off"
    OCCUPIED = "occupied"
    EXTENDED = "extended"
    ALWAYS = "always"


class Trigger(StrEnum):
    """What caused an evaluation."""

    ARRIVED = "arrived"
    CLEARED = "cleared"
    OTHER = "other"


class HowManual(StrEnum):
    """How a light became manual: on by hand, off by hand, or marked by a switch."""

    ON = "on"
    OFF = "off"
    MARKED = "marked"


@dataclass(frozen=True)
class AreaFacts:
    """The facts about an area that the rules read."""

    presence: Presence
    sleep: bool  # Sleep entity is on (False if there is no entity)
    accent: bool
    dark: bool  # True = dark. Meaningful only if has_dark_entity
    has_sleep_entity: bool
    has_accent_entity: bool
    has_dark_entity: bool
    extended_time: int  # minutes, shown in the Reason text


@dataclass(frozen=True)
class CategorySettings:
    """The rules of one light category."""

    category: str  # e.g. "overhead_lights"
    lights: tuple[str, ...]
    choices: Mapping[Situation, Choice]  # always all four keys
    dark_only: bool
    arrive_or_clear: bool


@dataclass(frozen=True)
class HeldResult:
    """A result kept until the next arrival or clear."""

    on: bool
    trigger: Literal[Trigger.ARRIVED, Trigger.CLEARED]


@dataclass(frozen=True)
class ManualRecord:
    """Record of a manual light."""

    since: datetime  # timezone-aware
    how: HowManual


@dataclass(frozen=True)
class LightDecision:
    """The decision for one light."""

    entity_id: str
    state: bool | None  # True on, False off, None = do not command
    reason: str


@dataclass(frozen=True)
class AreaEvaluation:
    """The result of evaluating all categories of an area."""

    lights: Mapping[str, LightDecision]  # every light in a category
    held: Mapping[
        str, HeldResult
    ]  # new Held_Results by category (only categories with the Arrive_Or_Clear_Option)


@dataclass(frozen=True)
class TrackerChange:
    """A change in the set of manual lights."""

    kind: Literal["marked", "cleared", "restored"]
    lights: frozenset[str]
