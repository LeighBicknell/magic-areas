"""Options form for the light rules (schema, summary and submit parsing).

No Home Assistant state is used here. The form works on unsaved area options,
so the caller decides which entities exist and passes that in a FormContext.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol

from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from custom_components.magic_areas.const import (
    LIGHT_GROUP_CATEGORIES,
    LIGHT_RULES_KEY_ARRIVE_OR_CLEAR,
    LIGHT_RULES_KEY_UNCATEGORISED,
)
from custom_components.magic_areas.light_control.settings import (
    default_category_settings,
)
from custom_components.magic_areas.light_control.types import (
    CategorySettings,
    Choice,
    Situation,
)

# Field names. Each category is a section whose key is the category id.
FIELD_LIGHTS = "lights"
FIELD_CHOICE_PREFIX = "choice_"
FIELD_DARK_ONLY = "dark_only"
FIELD_ARRIVE_OR_CLEAR = LIGHT_RULES_KEY_ARRIVE_OR_CLEAR
FIELD_UNCATEGORISED = LIGHT_RULES_KEY_UNCATEGORISED

SELECTOR_TRANSLATION_KEY = "light_rules_choice"

# English texts. The translations in en.json use the same strings.
CHOICE_LABELS: dict[Choice, str] = {
    Choice.OFF: "Off",
    Choice.OCCUPIED: "On while occupied",
    Choice.EXTENDED: "On once occupied for {minutes} min",
    Choice.ALWAYS: "On, even when the room is clear",
}
SITUATION_LABELS: dict[Situation, str] = {
    Situation.NORMAL: "Normally",
    Situation.SLEEP: "While Sleep is on",
    Situation.ACCENT: "While Accent is on",
    Situation.BOTH: "While Sleep and Accent are both on",
}
DARK_ONLY_LABEL = "Only on when it's dark"
DARK_ONLY_HELP = "Turns these lights off when it gets bright."
ARRIVE_OR_CLEAR_LABEL = "Only switch when someone arrives or the room becomes clear"
ARRIVE_OR_CLEAR_HELP = (
    "While the room stays occupied, these lights aren't switched on or off again, "
    "including when it gets dark or bright."
)
LIGHTS_HELP = (
    "A light can be in more than one category. "
    "It is on if any of its categories turns it on."
)
UNCATEGORISED_LABEL = (
    "Turn off lights that aren't in any category when the room becomes clear"
)
UNCATEGORISED_NONE_TEXT = (
    "Every light in this area is in a category (as of when this form was opened)."
)
UNCATEGORISED_LIST_INTRO = (
    "These lights aren't in any category (as of when this form was opened):"
)
UNCATEGORISED_GROUP_TEMPLATE = (
    "{name} is a group of {members}. Turning it off also turns those lights off. "
    "To stop Magic Areas switching it, add it to Exclude entities in "
    "Basic area options."
)

SITUATION_HINT_SEPARATOR = "\n\n"
SITUATION_HINT_NEITHER = (
    "To also choose what these lights do while Sleep or Accent is on, set a "
    "Sleep entity or an Accent entity in Advanced area state tracking."
)
SITUATION_HINT_NO_ACCENT = (
    "To also choose what these lights do while Accent is on, set an Accent "
    "entity in Advanced area state tracking."
)
SITUATION_HINT_NO_SLEEP = (
    "To also choose what these lights do while Sleep is on, set a Sleep "
    "entity in Advanced area state tracking."
)
_SUMMARY_SITUATION_NAMES: dict[Situation, str] = {
    Situation.NORMAL: "Normally",
    Situation.SLEEP: "Sleep",
    Situation.ACCENT: "Accent",
    Situation.BOTH: "Both",
}


@dataclass(frozen=True)
class FormContext:
    """What the form needs to know about the area."""

    has_sleep_entity: bool
    has_accent_entity: bool
    has_dark_entity: bool
    extended_time: int
    area_lights: Sequence[str]  # lights offered in the pickers
    uncategorised_lights: Sequence[str]  # names for the help text
    # For each uncategorised light that is a light group: its member lights'
    # friendly names. Keyed by the light's name as in uncategorised_lights.
    uncategorised_groups: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


def _settings_for(
    category: str, current: Mapping[str, CategorySettings]
) -> CategorySettings:
    return current.get(category) or default_category_settings(category)


def choice_label(choice: Choice, extended_time: int) -> str:
    """Return the dropdown label of a Choice."""
    return CHOICE_LABELS[choice].format(minutes=extended_time)


def available_situations(ctx: FormContext) -> list[Situation]:
    """Return the Situations this area can be in, in display order."""
    situations = [Situation.NORMAL]
    if ctx.has_sleep_entity:
        situations.append(Situation.SLEEP)
    if ctx.has_accent_entity:
        situations.append(Situation.ACCENT)
    if ctx.has_sleep_entity and ctx.has_accent_entity:
        situations.append(Situation.BOTH)
    return situations


def category_summary(settings: CategorySettings, ctx: FormContext) -> str:
    """Return a one-line summary such as "1 light · Normally: occupied · when dark"."""
    if not settings.lights:
        return "no lights"
    count = len(settings.lights)
    parts = [f"{count} {'light' if count == 1 else 'lights'}"]
    for situation in available_situations(ctx):
        choice = settings.choices.get(situation, Choice.OFF)
        if choice is Choice.OFF:
            continue
        if choice is Choice.EXTENDED:
            word = f"after {ctx.extended_time} min"
        elif choice is Choice.ALWAYS:
            word = "always"
        else:
            word = "occupied"
        parts.append(f"{_SUMMARY_SITUATION_NAMES[situation]}: {word}")
    if len(parts) == 1:
        parts.append("always off")
    if ctx.has_dark_entity and settings.dark_only:
        parts.append("when dark")
    if settings.arrive_or_clear:
        parts.append("arrive/clear only")
    return " · ".join(parts)


def situation_hint(ctx: FormContext) -> str:
    """Return the step description line about a missing Sleep or Accent entity.

    The result is appended to the step description (``{situation_hint}`` in
    ``en.json``), which the frontend renders as markdown, so a non-empty
    result starts with a blank line to make it its own paragraph. When the
    area has both entities the result is empty and the description is
    unchanged.
    """
    if ctx.has_sleep_entity and ctx.has_accent_entity:
        return ""
    if ctx.has_sleep_entity:
        sentence = SITUATION_HINT_NO_ACCENT
    elif ctx.has_accent_entity:
        sentence = SITUATION_HINT_NO_SLEEP
    else:
        sentence = SITUATION_HINT_NEITHER
    return SITUATION_HINT_SEPARATOR + sentence


def uncategorised_help(
    names: Sequence[str], groups: Mapping[str, tuple[str, ...]] | None = None
) -> str:
    """Return the help text for the uncategorised lights setting.

    Home Assistant's options flow renders ``data_description`` with
    ``ha-markdown`` (frontend ``show-dialog-options-flow.ts``,
    ``renderShowFormStepFieldHelper``, with ``breaks``), so the text is a
    markdown bullet list with one line per light. A light that is a key of
    ``groups`` gets a line naming its member lights and the Exclude entities
    advice.
    """
    if not names:
        return UNCATEGORISED_NONE_TEXT
    groups = groups or {}
    lines = []
    for name in names:
        members = groups.get(name)
        if members:
            lines.append(
                "- "
                + UNCATEGORISED_GROUP_TEMPLATE.format(
                    name=name, members=", ".join(members)
                )
            )
        else:
            lines.append(f"- {name}")
    return UNCATEGORISED_LIST_INTRO + "\n\n" + "\n".join(lines)


def _choice_selector(ctx: FormContext) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(
                    value=choice.value, label=choice_label(choice, ctx.extended_time)
                )
                for choice in Choice
            ],
            mode=SelectSelectorMode.DROPDOWN,
            translation_key=SELECTOR_TRANSLATION_KEY,
        )
    )


def build_schema(
    ctx: FormContext,
    current: Mapping[str, CategorySettings],
    uncategorised: bool,
) -> vol.Schema:
    """Build the form schema: one collapsible section per category."""
    schema: dict[Any, Any] = {}
    for category in LIGHT_GROUP_CATEGORIES:
        settings = _settings_for(category, current)
        offered = list(dict.fromkeys([*ctx.area_lights, *settings.lights]))
        fields: dict[Any, Any] = {
            vol.Optional(
                FIELD_LIGHTS, description={"suggested_value": list(settings.lights)}
            ): EntitySelector(
                EntitySelectorConfig(
                    domain="light", multiple=True, include_entities=offered
                )
            ),
        }
        for situation in available_situations(ctx):
            fields[
                vol.Optional(
                    f"{FIELD_CHOICE_PREFIX}{situation.value}",
                    default=settings.choices.get(situation, Choice.OFF).value,
                )
            ] = _choice_selector(ctx)
        if ctx.has_dark_entity:
            fields[vol.Optional(FIELD_DARK_ONLY, default=settings.dark_only)] = (
                BooleanSelector()
            )
        fields[
            vol.Optional(FIELD_ARRIVE_OR_CLEAR, default=settings.arrive_or_clear)
        ] = BooleanSelector()
        schema[vol.Required(category)] = section(
            vol.Schema(fields), {"collapsed": False}
        )
    schema[vol.Optional(FIELD_UNCATEGORISED, default=uncategorised)] = BooleanSelector()
    return vol.Schema(schema)


def parse_submit(
    user_input: Mapping[str, Any],
    ctx: FormContext,
    current: Mapping[str, CategorySettings],
) -> tuple[dict[str, CategorySettings], bool]:
    """Turn submitted form data into settings.

    Situations the form did not show, and the Dark_Option when there is no
    Dark entity, keep their stored values (Requirements 10.8 and 10.10).
    """
    shown = available_situations(ctx)
    result: dict[str, CategorySettings] = {}
    for category in LIGHT_GROUP_CATEGORIES:
        stored = _settings_for(category, current)
        data = user_input.get(category) or {}
        choices: dict[Situation, Choice] = {}
        for situation in Situation:
            kept = stored.choices.get(situation, Choice.OFF)
            if situation in shown:
                with suppress(ValueError):
                    kept = Choice(
                        data.get(f"{FIELD_CHOICE_PREFIX}{situation.value}", kept)
                    )
            choices[situation] = kept
        dark_only = stored.dark_only
        if ctx.has_dark_entity:
            dark_only = bool(data.get(FIELD_DARK_ONLY, dark_only))
        result[category] = CategorySettings(
            category=category,
            lights=tuple(data.get(FIELD_LIGHTS, stored.lights)),
            choices=choices,
            dark_only=dark_only,
            arrive_or_clear=bool(
                data.get(FIELD_ARRIVE_OR_CLEAR, stored.arrive_or_clear)
            ),
        )
    return result, bool(user_input.get(FIELD_UNCATEGORISED, True))
