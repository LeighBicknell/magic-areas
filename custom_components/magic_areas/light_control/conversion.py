"""Convert the old light group settings to light rules (no hass).

The old `*_states` and `*_act_on` keys are never changed. The result only adds
the `light_rules` key (Requirements 8.1 to 8.20).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .settings import (
    DEFAULT_UNCATEGORISED_OFF_WHEN_CLEAR,
    default_category_settings,
    serialise,
)
from .types import CategorySettings, Choice, Situation
from custom_components.magic_areas.const import (
    AREA_STATE_ACCENT,
    AREA_STATE_EXTENDED,
    AREA_STATE_OCCUPIED,
    AREA_STATE_SLEEP,
    CONF_LIGHT_RULES,
    DEFAULT_EXTENDED_TIME,
    DEFAULT_LIGHT_GROUP_ACT_ON,
    LIGHT_GROUP_ACT_ON,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    LIGHT_GROUP_ACT_ON_STATE_CHANGE,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_GROUP_STATES,
)

# Old default states per category (OPTIONS_LIGHT_GROUP in const.py)
_OLD_DEFAULT_STATES: dict[str, list[str]] = {
    category: ([AREA_STATE_OCCUPIED] if category == "overhead_lights" else [])
    for category in LIGHT_GROUP_CATEGORIES
}


@dataclass(frozen=True)
class ConvertedCategory:
    """The converted rules of one category."""

    choices: Mapping[Situation, Choice]
    dark_only: bool  # always True
    arrive_or_clear: bool
    state_only_notice: bool


@dataclass(frozen=True)
class ConversionResult:
    """The converted feature config and the categories that need a notice."""

    feature_config: dict[str, Any]  # old keys unchanged + light_rules added
    state_only_categories: tuple[str, ...]  # categories that need a Repairs notice


def _all_off() -> dict[Situation, Choice]:
    return dict.fromkeys(Situation, Choice.OFF)


def convert_category(
    states: Sequence[str],
    act_on: Sequence[str],
    extended_time: int = DEFAULT_EXTENDED_TIME,  # noqa: ARG001
) -> ConvertedCategory:
    """Convert the old states list and "act on" list of one category.

    `extended_time` is accepted for the interface. The Choice is the same for any
    N, because the minutes are only shown in the Reason text.
    """
    old = set(states)
    acts = set(act_on)
    on_occupancy = LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE in acts
    on_state = LIGHT_GROUP_ACT_ON_STATE_CHANGE in acts

    if not on_occupancy and not on_state:
        return ConvertedCategory(_all_off(), True, False, False)

    choices = _all_off()
    if AREA_STATE_OCCUPIED in old:
        choices[Situation.NORMAL] = Choice.OCCUPIED
    elif AREA_STATE_EXTENDED in old:
        choices[Situation.NORMAL] = Choice.EXTENDED
    if AREA_STATE_SLEEP in old:
        choices[Situation.SLEEP] = Choice.OCCUPIED
    if AREA_STATE_ACCENT in old:
        choices[Situation.ACCENT] = Choice.OCCUPIED
    if AREA_STATE_SLEEP in old or AREA_STATE_ACCENT in old:
        choices[Situation.BOTH] = Choice.OCCUPIED

    if on_occupancy and on_state:
        return ConvertedCategory(choices, True, False, False)
    if on_occupancy:
        return ConvertedCategory(choices, True, True, False)
    return ConvertedCategory(choices, True, False, True)


def _as_list(value: Any, default: Sequence[str]) -> list[str]:
    if value is None:
        return list(default)
    if isinstance(value, str):
        return [value]
    return list(value)


def _lights(feature_config: Mapping[str, Any], category: str) -> tuple[str, ...]:
    lights = feature_config.get(category) or ()
    if isinstance(lights, str):
        return (lights,)
    return tuple(lights)


def convert_feature_config(
    feature_config: Mapping[str, Any], *, is_meta: bool
) -> ConversionResult:
    """Add `light_rules` to a light groups feature config.

    Meta areas and configs that already have `light_rules` are returned
    unchanged, with no notices.
    """
    if is_meta or CONF_LIGHT_RULES in feature_config:
        return ConversionResult(dict(feature_config), ())

    settings: dict[str, CategorySettings] = {}
    notices: list[str] = []
    for category in LIGHT_GROUP_CATEGORIES:
        lights = _lights(feature_config, category)
        if not lights:
            settings[category] = default_category_settings(category)
            continue
        converted = convert_category(
            _as_list(
                feature_config.get(LIGHT_GROUP_STATES[category]),
                _OLD_DEFAULT_STATES[category],
            ),
            _as_list(
                feature_config.get(LIGHT_GROUP_ACT_ON[category]),
                DEFAULT_LIGHT_GROUP_ACT_ON,
            ),
        )
        settings[category] = CategorySettings(
            category=category,
            lights=lights,
            choices=converted.choices,
            dark_only=converted.dark_only,
            arrive_or_clear=converted.arrive_or_clear,
        )
        if converted.state_only_notice:
            notices.append(category)

    result = dict(feature_config)
    result[CONF_LIGHT_RULES] = serialise(settings, DEFAULT_UNCATEGORISED_OFF_WHEN_CLEAR)
    return ConversionResult(result, tuple(notices))
