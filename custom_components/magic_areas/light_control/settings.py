"""Settings schema for the light rules (no hass).

The lights of each category stay under their old keys (for example
`overhead_lights`). Everything else lives under `light_rules`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import logging
from typing import Any

from .types import CategorySettings, Choice, Situation
from custom_components.magic_areas.const import (
    CONF_ACCENT_LIGHTS,
    CONF_LIGHT_RULES,
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    CONF_TASK_LIGHTS,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_RULES_KEY_ARRIVE_OR_CLEAR,
    LIGHT_RULES_KEY_CATEGORIES,
    LIGHT_RULES_KEY_CHOICES,
    LIGHT_RULES_KEY_DARK_ONLY,
    LIGHT_RULES_KEY_UNCATEGORISED,
    LIGHT_RULES_KEY_VERSION,
)

_LOGGER = logging.getLogger(__name__)

SETTINGS_VERSION = 1


def _choices(**by_situation: Choice) -> dict[Situation, Choice]:
    """Build a full Choice mapping, Off for every Situation not given."""
    return {
        situation: by_situation.get(situation.value, Choice.OFF)
        for situation in Situation
    }


# Requirement 7.1 to 7.4
CHOICE_DEFAULTS: dict[str, dict[Situation, Choice]] = {
    CONF_OVERHEAD_LIGHTS: _choices(normal=Choice.OCCUPIED),
    CONF_SLEEP_LIGHTS: _choices(sleep=Choice.OCCUPIED, both=Choice.OCCUPIED),
    CONF_ACCENT_LIGHTS: _choices(accent=Choice.OCCUPIED, both=Choice.OCCUPIED),
    CONF_TASK_LIGHTS: _choices(),
}

DEFAULT_DARK_ONLY = True  # Requirement 7.5
DEFAULT_ARRIVE_OR_CLEAR = False
DEFAULT_UNCATEGORISED_OFF_WHEN_CLEAR = True  # Requirement 7.6


def _default_choices(category: str) -> dict[Situation, Choice]:
    """Return a copy of the default Choices of a category."""
    return dict(CHOICE_DEFAULTS.get(category, _choices()))


def default_category_settings(
    category: str, lights: Sequence[str] = ()
) -> CategorySettings:
    """Return the default settings of a category with the given lights."""
    return CategorySettings(
        category=category,
        lights=tuple(lights),
        choices=_default_choices(category),
        dark_only=DEFAULT_DARK_ONLY,
        arrive_or_clear=DEFAULT_ARRIVE_OR_CLEAR,
    )


def _stored_rules(feature_config: Mapping[str, Any]) -> Mapping[str, Any]:
    rules = feature_config.get(CONF_LIGHT_RULES)
    return rules if isinstance(rules, Mapping) else {}


def _parse_choice(value: Any, category: str, situation: Situation) -> Choice:
    """Parse a stored Choice. Unknown values load as Off with a warning."""
    try:
        return Choice(value)
    except ValueError:
        _LOGGER.warning(
            "Unknown light rules choice %r for %s / %s, using off",
            value,
            category,
            situation.value,
        )
        return Choice.OFF


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def load_category_settings(
    feature_config: Mapping[str, Any], category: str
) -> CategorySettings:
    """Load the settings of one category."""
    lights = feature_config.get(category) or ()
    if isinstance(lights, str):
        lights = (lights,)
    defaults = default_category_settings(category, lights)

    stored_category = _stored_rules(feature_config).get(LIGHT_RULES_KEY_CATEGORIES, {})
    stored = (
        stored_category.get(category) if isinstance(stored_category, Mapping) else None
    )
    if not isinstance(stored, Mapping):
        return defaults

    stored_choices = stored.get(LIGHT_RULES_KEY_CHOICES)
    if not isinstance(stored_choices, Mapping):
        stored_choices = {}

    choices: dict[Situation, Choice] = {}
    for situation in Situation:
        if situation.value in stored_choices:
            choices[situation] = _parse_choice(
                stored_choices[situation.value], category, situation
            )
        else:
            choices[situation] = defaults.choices[situation]

    return CategorySettings(
        category=category,
        lights=defaults.lights,
        choices=choices,
        dark_only=_bool(stored.get(LIGHT_RULES_KEY_DARK_ONLY), defaults.dark_only),
        arrive_or_clear=_bool(
            stored.get(LIGHT_RULES_KEY_ARRIVE_OR_CLEAR), defaults.arrive_or_clear
        ),
    )


def load_all(
    feature_config: Mapping[str, Any],
) -> tuple[dict[str, CategorySettings], bool]:
    """Load all categories and the Uncategorised_Lights flag."""
    settings = {
        category: load_category_settings(feature_config, category)
        for category in LIGHT_GROUP_CATEGORIES
    }
    uncategorised = _bool(
        _stored_rules(feature_config).get(LIGHT_RULES_KEY_UNCATEGORISED),
        DEFAULT_UNCATEGORISED_OFF_WHEN_CLEAR,
    )
    return settings, uncategorised


def serialise(
    settings_by_category: Mapping[str, CategorySettings], uncategorised: bool
) -> dict[str, Any]:
    """Return the full `light_rules` value. Lights are not part of it."""
    return {
        LIGHT_RULES_KEY_VERSION: SETTINGS_VERSION,
        LIGHT_RULES_KEY_CATEGORIES: {
            category: {
                LIGHT_RULES_KEY_CHOICES: {
                    situation.value: Choice(settings.choices[situation]).value
                    for situation in Situation
                },
                LIGHT_RULES_KEY_DARK_ONLY: settings.dark_only,
                LIGHT_RULES_KEY_ARRIVE_OR_CLEAR: settings.arrive_or_clear,
            }
            for category, settings in settings_by_category.items()
        },
        LIGHT_RULES_KEY_UNCATEGORISED: uncategorised,
    }


def merge_into_feature_config(
    feature_config: Mapping[str, Any],
    settings_by_category: Mapping[str, CategorySettings],
    uncategorised: bool,
) -> dict[str, Any]:
    """Return a copy of the feature config with the new settings.

    Replaces `light_rules` and the lights keys. Every other key, including the
    old `*_states` and `*_act_on` keys, is left as it is.
    """
    merged = dict(feature_config)
    merged[CONF_LIGHT_RULES] = serialise(settings_by_category, uncategorised)
    for category, settings in settings_by_category.items():
        merged[category] = list(settings.lights)
    return merged
