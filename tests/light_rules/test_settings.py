"""Tests for light_control.settings and the legacy oracle."""

# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

import logging
import random

import pytest

from .legacy_oracle import run_legacy
from custom_components.magic_areas.const import (
    CONF_ACCENT_LIGHTS,
    CONF_ACCENT_LIGHTS_ACT_ON,
    CONF_ACCENT_LIGHTS_STATES,
    CONF_LIGHT_RULES,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_SLEEP_LIGHTS,
    CONF_TASK_LIGHTS,
    LIGHT_GROUP_CATEGORIES,
)
from custom_components.magic_areas.light_control.settings import (
    CHOICE_DEFAULTS,
    default_category_settings,
    load_all,
    load_category_settings,
    merge_into_feature_config,
    serialise,
)
from custom_components.magic_areas.light_control.types import (
    CategorySettings,
    Choice,
    Situation,
)

N, S, A, B = Situation.NORMAL, Situation.SLEEP, Situation.ACCENT, Situation.BOTH
OFF, OCC = Choice.OFF, Choice.OCCUPIED


def _choices(settings: CategorySettings) -> dict[Situation, Choice]:
    return dict(settings.choices)


# --- Requirement 7 defaults ---


def test_default_choices_per_category() -> None:
    """Requirement 7.1 to 7.4."""
    assert _choices(default_category_settings(CONF_OVERHEAD_LIGHTS)) == {
        N: OCC,
        S: OFF,
        A: OFF,
        B: OFF,
    }
    assert _choices(default_category_settings(CONF_SLEEP_LIGHTS)) == {
        N: OFF,
        S: OCC,
        A: OFF,
        B: OCC,
    }
    assert _choices(default_category_settings(CONF_ACCENT_LIGHTS)) == {
        N: OFF,
        S: OFF,
        A: OCC,
        B: OCC,
    }
    assert _choices(default_category_settings(CONF_TASK_LIGHTS)) == dict.fromkeys(
        Situation, OFF
    )


def test_default_options_and_lights() -> None:
    """Requirement 7.5, 7.6."""
    for category in LIGHT_GROUP_CATEGORIES:
        settings = default_category_settings(category, ["light.a"])
        assert settings.dark_only is True
        assert settings.arrive_or_clear is False
        assert settings.lights == ("light.a",)
        assert set(settings.choices) == set(Situation)
    _, uncategorised = load_all({})
    assert uncategorised is True


def test_choice_defaults_cover_all_categories_and_situations() -> None:
    """CHOICE_DEFAULTS has every category with all four Situations."""
    assert set(CHOICE_DEFAULTS) == set(LIGHT_GROUP_CATEGORIES)
    for choices in CHOICE_DEFAULTS.values():
        assert set(choices) == set(Situation)


# --- Missing keys ---


def test_missing_light_rules_gives_defaults_with_lights() -> None:
    """No light_rules key: defaults, lights from the old key."""
    config = {CONF_OVERHEAD_LIGHTS: ["light.o1", "light.o2"]}
    loaded = load_category_settings(config, CONF_OVERHEAD_LIGHTS)
    assert loaded == default_category_settings(
        CONF_OVERHEAD_LIGHTS, ["light.o1", "light.o2"]
    )
    assert load_category_settings({}, CONF_TASK_LIGHTS).lights == ()


def test_missing_situation_key_uses_default() -> None:
    """A Situation missing from stored choices loads its default."""
    config = {
        CONF_LIGHT_RULES: {
            "categories": {CONF_OVERHEAD_LIGHTS: {"choices": {"sleep": "always"}}}
        }
    }
    loaded = load_category_settings(config, CONF_OVERHEAD_LIGHTS)
    assert loaded.choices[S] == Choice.ALWAYS
    assert loaded.choices[N] == OCC
    assert loaded.dark_only is True
    assert loaded.arrive_or_clear is False


def test_uncategorised_flag_loaded() -> None:
    """The area-wide flag is read from light_rules."""
    config = {CONF_LIGHT_RULES: {"uncategorised_off_when_clear": False}}
    assert load_all(config)[1] is False


def test_serialise_shape() -> None:
    """The serialised value has the documented shape and no lights."""
    settings = {
        c: default_category_settings(c, ["light.x"]) for c in LIGHT_GROUP_CATEGORIES
    }
    value = serialise(settings, True)
    assert value["version"] == 1
    assert value["uncategorised_off_when_clear"] is True
    assert value["categories"][CONF_OVERHEAD_LIGHTS] == {
        "choices": {
            "normal": "occupied",
            "sleep": "off",
            "accent": "off",
            "both": "off",
        },
        "dark_only": True,
        "arrive_or_clear": False,
    }
    assert "light.x" not in str(value)


def test_merge_keeps_old_keys_and_input() -> None:
    """Old keys are untouched, the input mapping is not modified."""
    base = {
        CONF_OVERHEAD_LIGHTS: ["light.old"],
        CONF_OVERHEAD_LIGHTS_STATES: ["occupied"],
        CONF_ACCENT_LIGHTS_STATES: ["accented"],
        CONF_ACCENT_LIGHTS_ACT_ON: ["state"],
        "notification_states": ["x"],
    }
    snapshot = {k: list(v) for k, v in base.items()}
    settings = {
        c: default_category_settings(
            c, ["light.new"] if c == CONF_OVERHEAD_LIGHTS else ()
        )
        for c in LIGHT_GROUP_CATEGORIES
    }
    merged = merge_into_feature_config(base, settings, False)
    assert base == snapshot
    assert CONF_LIGHT_RULES in merged
    assert merged[CONF_OVERHEAD_LIGHTS] == ["light.new"]
    for key in (
        CONF_OVERHEAD_LIGHTS_STATES,
        CONF_ACCENT_LIGHTS_STATES,
        CONF_ACCENT_LIGHTS_ACT_ON,
        "notification_states",
    ):
        assert merged[key] == base[key]


# --- Property tests ---


def _random_settings(rng: random.Random, category: str) -> CategorySettings:
    lights = tuple(f"light.{category}_{i}" for i in range(rng.randint(0, 3)))
    return CategorySettings(
        category=category,
        lights=lights,
        choices={s: rng.choice(list(Choice)) for s in Situation},
        dark_only=rng.choice([True, False]),
        arrive_or_clear=rng.choice([True, False]),
    )


def test_property_8_settings_round_trip() -> None:
    """Property 8: settings round trip.

    **Validates: Requirements 6.1, 6.2, 6.3, 6.5**
    """
    rng = random.Random(8)
    for _ in range(300):
        settings = {c: _random_settings(rng, c) for c in LIGHT_GROUP_CATEGORIES}
        uncategorised = rng.choice([True, False])
        base = {"notification_states": ["x"], CONF_OVERHEAD_LIGHTS_STATES: ["sleep"]}
        merged = merge_into_feature_config(base, settings, uncategorised)
        loaded, loaded_uncategorised = load_all(merged)
        assert loaded == settings
        assert loaded_uncategorised is uncategorised
        assert merged["notification_states"] == ["x"]
        assert merged[CONF_OVERHEAD_LIGHTS_STATES] == ["sleep"]


def test_property_9_unknown_choice_loads_as_off(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Property 9: an unknown Choice loads as Off and logs a warning.

    **Validates: Requirements 6.6**
    """
    rng = random.Random(9)
    junk = ["", "bogus", "ON", "Occupied", "1", None, 5, ["on"]]
    for _ in range(100):
        category = rng.choice(LIGHT_GROUP_CATEGORIES)
        situation = rng.choice(list(Situation))
        value = rng.choice(junk)
        other = {s: rng.choice(list(Choice)) for s in Situation}
        stored = {s.value: c.value for s, c in other.items()}
        stored[situation.value] = value
        config = {CONF_LIGHT_RULES: {"categories": {category: {"choices": stored}}}}
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            loaded = load_category_settings(config, category)
        assert loaded.choices[situation] == Choice.OFF
        for s in Situation:
            if s != situation:
                assert loaded.choices[s] == other[s]
        assert any(r.levelno == logging.WARNING for r in caplog.records)


# --- Legacy oracle, checked once against the old behaviour ---

BOTH = ["occupancy", "state"]
CASES = [
    # (assigned, act_on, area_states, occupied, new, lost, expected)
    (["occupied"], BOTH, ["occupied"], True, ["occupied"], [], ["turn_on"]),
    (["occupied"], BOTH, [], False, ["clear"], ["occupied"], ["reset_control"]),
    (["occupied"], BOTH, ["occupied", "bright"], True, ["bright"], [], ["turn_off"]),
    (["occupied"], BOTH, ["occupied", "bright"], True, ["bright", "occupied"], [], []),
    ([], BOTH, ["occupied"], True, ["occupied"], [], []),
    (["occupied"], BOTH, [], False, ["sleep"], [], []),
    (["sleep"], BOTH, ["occupied", "sleep"], True, ["sleep"], [], ["turn_on"]),
    (["sleep"], BOTH, ["occupied"], True, [], ["sleep"], ["turn_off"]),
    (["sleep"], ["occupancy"], ["occupied", "sleep"], True, ["sleep"], [], []),
    (["sleep"], ["state"], ["occupied", "sleep"], True, ["occupied"], [], []),
    (["sleep"], BOTH, ["occupied"], True, ["occupied"], [], []),
    (["sleep"], BOTH, ["occupied", "dark"], True, ["dark"], [], []),
    (
        ["occupied"],
        BOTH,
        ["occupied", "accented"],
        True,
        ["accented"],
        [],
        ["turn_off"],
    ),
    (
        ["occupied", "sleep"],
        BOTH,
        ["occupied", "sleep"],
        True,
        ["sleep"],
        [],
        ["turn_on"],
    ),
]


@pytest.mark.parametrize(
    ("assigned", "act_on", "area_states", "occupied", "new", "lost", "expected"),
    CASES,
)
# pylint: disable-next=too-many-positional-arguments
def test_legacy_oracle_matches_old_behaviour(
    assigned, act_on, area_states, occupied, new, lost, expected
) -> None:
    """The oracle reproduces the old `state_change_secondary` outcomes."""
    assert (
        run_legacy(
            assigned_states=assigned,
            act_on=act_on,
            area_states=area_states,
            occupied=occupied,
            new_states=new,
            lost_states=lost,
        )
        == expected
    )
