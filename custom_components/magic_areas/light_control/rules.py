"""Pure rules for deciding whether light categories are on or off.

This module imports only the shared types and the standard library.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from enum import StrEnum

from .types import (
    AreaEvaluation,
    AreaFacts,
    CategorySettings,
    Choice,
    HeldResult,
    HowManual,
    LightDecision,
    ManualRecord,
    Presence,
    Situation,
    Trigger,
)

LIGHT_CONTROL_OFF_REASON = "Light control is off"

CATEGORY_NAMES = {
    "overhead_lights": "Overhead lights",
    "sleep_lights": "Sleep lights",
    "accent_lights": "Accent lights",
    "task_lights": "Task lights",
}

_SITUATION_NAMES = {
    Situation.NORMAL: "Normally",
    Situation.SLEEP: "Sleep",
    Situation.ACCENT: "Accent",
    Situation.BOTH: "Sleep and Accent",
}

_OFF_WHILE = {
    Situation.NORMAL: "Off normally",
    Situation.SLEEP: "Off while Sleep is on",
    Situation.ACCENT: "Off while Accent is on",
    Situation.BOTH: "Off while Sleep and Accent are both on",
}

_MANUAL_HOW = {
    HowManual.ON: "switched on by hand",
    HowManual.OFF: "switched off by hand",
    HowManual.MARKED: "set to manual",
}

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class CategoryWhy(StrEnum):
    """Why a category came out on or off."""

    CHOICE_ON = "choice_on"
    CHOICE_OFF = "choice_off"
    DARK_GATE = "dark_gate"
    HELD = "held"
    NO_LIGHTS = "no_lights"


@dataclass(frozen=True)
class CategoryOutcome:
    """The result of one category, with what the Reason needs."""

    on: bool
    held: HeldResult | None  # the new Held_Result to store, or None to leave unchanged
    why: CategoryWhy
    situation: Situation
    choice: Choice


def select_situation(facts: AreaFacts) -> Situation:
    """Return the one Situation that applies.

    Sleep counts only when there is a Sleep entity, Accent only when there is
    an Accent entity.
    """
    sleep = facts.sleep and facts.has_sleep_entity
    accent = facts.accent and facts.has_accent_entity
    if sleep and accent:
        return Situation.BOTH
    if sleep:
        return Situation.SLEEP
    if accent:
        return Situation.ACCENT
    return Situation.NORMAL


def choice_result(choice: Choice, presence: Presence) -> bool:
    """Return whether a Choice is on for a Presence."""
    if choice == Choice.ALWAYS:
        return True
    if choice == Choice.OCCUPIED:
        return presence != Presence.CLEAR
    if choice == Choice.EXTENDED:
        return presence == Presence.EXTENDED
    return False


def evaluate_category(
    settings: CategorySettings,
    facts: AreaFacts,
    trigger: Trigger,
    held: HeldResult | None,
) -> CategoryOutcome:
    """Evaluate one category.

    The previous Held_Result is an input and the new one is in the outcome.
    """
    situation = select_situation(facts)
    choice = settings.choices.get(situation, Choice.OFF)

    if not settings.lights:
        return CategoryOutcome(False, None, CategoryWhy.NO_LIGHTS, situation, choice)

    if (
        settings.arrive_or_clear
        and trigger == Trigger.OTHER
        and facts.presence != Presence.CLEAR
        and held is not None
    ):
        return CategoryOutcome(held.on, None, CategoryWhy.HELD, situation, choice)

    if settings.dark_only and facts.has_dark_entity and not facts.dark:
        on = False
        why = CategoryWhy.DARK_GATE
    else:
        on = choice_result(choice, facts.presence)
        why = CategoryWhy.CHOICE_ON if on else CategoryWhy.CHOICE_OFF

    new_held: HeldResult | None = None
    if settings.arrive_or_clear and trigger in (Trigger.ARRIVED, Trigger.CLEARED):
        new_held = HeldResult(on=on, trigger=trigger)
    return CategoryOutcome(on, new_held, why, situation, choice)


def trigger_from_state_changes(
    new_states: Collection[str], lost_states: Collection[str]
) -> Trigger:
    """Return the Trigger of an area state event."""
    if "occupied" in new_states:
        return Trigger.ARRIVED
    if "clear" in new_states:
        return Trigger.CLEARED
    return Trigger.OTHER


def changed_inputs(
    new_states: Collection[str], lost_states: Collection[str]
) -> frozenset[str]:
    """Return which of sleep, accent and dark changed."""
    mapping = {
        "sleep": "sleep",
        "accented": "accent",
        "dark": "dark",
        "bright": "dark",
    }
    return frozenset(
        mapping[state] for state in (*new_states, *lost_states) if state in mapping
    )


def is_reset_point(trigger: Trigger, facts: AreaFacts, changed: frozenset[str]) -> bool:
    """Return True if manual lights are cleared at this point."""
    if trigger == Trigger.CLEARED:
        return True
    return (
        trigger == Trigger.OTHER
        and facts.presence == Presence.CLEAR
        and bool(changed & {"sleep", "accent", "dark"})
    )


def format_since(since: datetime, now: datetime, tz: tzinfo) -> str:
    """Format a time in local time: '21:14', or '15 Dec 21:14' if not today."""
    local = since.astimezone(tz)
    if local.date() == now.astimezone(tz).date():
        return f"{local:%H:%M}"
    return f"{local.day} {_MONTHS[local.month - 1]} {local:%H:%M}"


def manual_reason(record: ManualRecord, now: datetime, tz: tzinfo) -> str:
    """Return the Reason for a Manual_Light."""
    since = format_since(record.since, now, tz)
    return f"Manual since {since} ({_MANUAL_HOW[record.how]})"


def category_name(category: str) -> str:
    """Return the display name of a category."""
    return CATEGORY_NAMES.get(category, category.replace("_", " ").capitalize())


def choice_phrase(choice: Choice, extended_time: int) -> str:
    """Return the phrase for a Choice, e.g. 'on while occupied'."""
    if choice == Choice.OCCUPIED:
        return "on while occupied"
    if choice == Choice.EXTENDED:
        return f"on once occupied for {extended_time} min"
    if choice == Choice.ALWAYS:
        return "on, even when the room is clear"
    return "off"


def _held_part(category: str, held: HeldResult | None) -> str:
    when = (
        "clear" if held is not None and held.trigger == Trigger.CLEARED else "occupied"
    )
    return (
        f"Kept since the room became {when} "
        f"({category_name(category)}: only switch when someone arrives "
        "or the room becomes clear)"
    )


def _category_part(
    settings: CategorySettings,
    outcome: CategoryOutcome,
    facts: AreaFacts,
    held: HeldResult | None,
) -> str:
    """Return the Reason part of one category (without On/Off prefix)."""
    name = category_name(settings.category)
    if outcome.why == CategoryWhy.HELD:
        return _held_part(settings.category, held)
    if outcome.why == CategoryWhy.DARK_GATE:
        return f"{name} only on when it's dark"
    phrase = choice_phrase(outcome.choice, facts.extended_time)
    if outcome.on:
        return f"{name} ({_SITUATION_NAMES[outcome.situation]}: {phrase})"
    if outcome.choice == Choice.OFF:
        return f"{name}: {_OFF_WHILE[outcome.situation]}"
    if outcome.choice == Choice.EXTENDED and facts.presence == Presence.OCCUPIED:
        return f"{name}: {phrase[0].upper()}{phrase[1:]} (not occupied that long yet)"
    return f"{name}: {phrase[0].upper()}{phrase[1:]} (room is clear)"


def evaluate_area(
    categories: Sequence[CategorySettings],
    facts: AreaFacts,
    trigger: Trigger,
    held: Mapping[str, HeldResult],
    manual: Mapping[str, ManualRecord],
    *,
    light_control_on: bool,
    now: datetime,
    tz: tzinfo,
) -> AreaEvaluation:
    """Decide every light of the area and write its Reason."""
    outcomes = [
        evaluate_category(settings, facts, trigger, held.get(settings.category))
        for settings in categories
    ]
    new_held = {
        settings.category: outcome.held
        for settings, outcome in zip(categories, outcomes, strict=True)
        if settings.arrive_or_clear and outcome.held is not None
    }

    members: dict[str, list[int]] = {}
    for index, settings in enumerate(categories):
        for entity_id in settings.lights:
            indexes = members.setdefault(entity_id, [])
            if index not in indexes:
                indexes.append(index)

    lights: dict[str, LightDecision] = {}
    for entity_id, indexes in members.items():
        if not light_control_on:
            lights[entity_id] = LightDecision(entity_id, None, LIGHT_CONTROL_OFF_REASON)
            continue
        record = manual.get(entity_id)
        if record is not None:
            lights[entity_id] = LightDecision(
                entity_id, None, manual_reason(record, now, tz)
            )
            continue

        def part(index: int) -> str:
            settings = categories[index]
            return _category_part(
                settings, outcomes[index], facts, held.get(settings.category)
            )

        on_indexes = [i for i in indexes if outcomes[i].on]
        if on_indexes:
            reason = "On: " + "; ".join(part(i) for i in on_indexes)
            lights[entity_id] = LightDecision(entity_id, True, reason)
            continue
        parts = [part(i) for i in indexes]
        only_gates = all(
            outcomes[i].why in (CategoryWhy.DARK_GATE, CategoryWhy.HELD)
            for i in indexes
        )
        if only_gates:
            reason = "Off: " + "; ".join(parts)
        else:
            reason = "Off: no category turns it on (" + "; ".join(parts) + ")"
        lights[entity_id] = LightDecision(entity_id, False, reason)

    return AreaEvaluation(lights=lights, held=new_held)
