"""Tests for light_control.conversion.

Accepted differences between the old behaviour (the oracle) and the converted
rules. They are not failures and the comparison below leaves them out:

* Arrive-or-clear: with "act on occupancy only" the new rules hold the result of
  the last arrival or clear, and the new Dark option blocks the old "bright
  turns lights off" path, so the bright cases are not compared.
* Shared lights: the old groups raced each other, the new rules are
  deterministic (on wins).
* State only: the old behaviour cannot be reproduced. It converts to the same
  Choices with Arrive_Or_Clear unticked and a Repairs notice.
"""

# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

from collections.abc import Iterable
import copy
import itertools
import random

import pytest

from .legacy_oracle import run_legacy
from custom_components.magic_areas.const import (
    CONF_ACCENT_LIGHTS,
    CONF_ACCENT_LIGHTS_ACT_ON,
    CONF_ACCENT_LIGHTS_STATES,
    CONF_LIGHT_RULES,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_SLEEP_LIGHTS,
    CONF_SLEEP_LIGHTS_ACT_ON,
    CONF_SLEEP_LIGHTS_STATES,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS_STATES,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_GROUP_FEATURE_SCHEMA,
)
from custom_components.magic_areas.light_control.conversion import (
    ConversionResult,
    ConvertedCategory,
    convert_category,
    convert_feature_config,
)
from custom_components.magic_areas.light_control.rules import evaluate_category
from custom_components.magic_areas.light_control.settings import (
    default_category_settings,
    load_all,
)
from custom_components.magic_areas.light_control.types import (
    AreaFacts,
    CategorySettings,
    Choice,
    Presence,
    Situation,
    Trigger,
)

N, S, A, B = Situation.NORMAL, Situation.SLEEP, Situation.ACCENT, Situation.BOTH
OFF, OCC, EXT = Choice.OFF, Choice.OCCUPIED, Choice.EXTENDED
BOTH_ACT = ["occupancy", "state"]

# --- Old schema and defaults, copied from const.py (lines 938-959 and 1214-1228) ---
OLD_SCHEMA_DEFAULTS = {
    CONF_OVERHEAD_LIGHTS: [],
    CONF_OVERHEAD_LIGHTS_STATES: ["occupied"],
    CONF_OVERHEAD_LIGHTS_ACT_ON: ["occupancy", "state"],
    CONF_SLEEP_LIGHTS: [],
    CONF_SLEEP_LIGHTS_STATES: [],
    CONF_SLEEP_LIGHTS_ACT_ON: ["occupancy", "state"],
    CONF_ACCENT_LIGHTS: [],
    CONF_ACCENT_LIGHTS_STATES: [],
    CONF_ACCENT_LIGHTS_ACT_ON: ["occupancy", "state"],
    CONF_TASK_LIGHTS: [],
    CONF_TASK_LIGHTS_STATES: [],
    CONF_TASK_LIGHTS_ACT_ON: ["occupancy", "state"],
}
STATES_KEY = {
    CONF_OVERHEAD_LIGHTS: CONF_OVERHEAD_LIGHTS_STATES,
    CONF_SLEEP_LIGHTS: CONF_SLEEP_LIGHTS_STATES,
    CONF_ACCENT_LIGHTS: CONF_ACCENT_LIGHTS_STATES,
    CONF_TASK_LIGHTS: CONF_TASK_LIGHTS_STATES,
}
ACT_ON_KEY = {
    CONF_OVERHEAD_LIGHTS: CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_SLEEP_LIGHTS: CONF_SLEEP_LIGHTS_ACT_ON,
    CONF_ACCENT_LIGHTS: CONF_ACCENT_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS: CONF_TASK_LIGHTS_ACT_ON,
}
OLD_STATES = ["occupied", "extended", "sleep", "accented"]


def _choices(c: ConvertedCategory) -> dict[Situation, Choice]:
    return dict(c.choices)


def _subsets(items: list[str]) -> Iterable[list[str]]:
    for size in range(len(items) + 1):
        for combo in itertools.combinations(items, size):
            yield list(combo)


# ----------------------------------------------------------------------------
# Example tests: the table of Requirement 8
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (["occupied"], {N: OCC, S: OFF, A: OFF, B: OFF}),
        (["extended"], {N: EXT, S: OFF, A: OFF, B: OFF}),
        (["occupied", "extended"], {N: OCC, S: OFF, A: OFF, B: OFF}),
        (["sleep"], {N: OFF, S: OCC, A: OFF, B: OCC}),
        (["accented"], {N: OFF, S: OFF, A: OCC, B: OCC}),
        (["sleep", "accented"], {N: OFF, S: OCC, A: OCC, B: OCC}),
        (["occupied", "sleep"], {N: OCC, S: OCC, A: OFF, B: OCC}),
        (["occupied", "accented"], {N: OCC, S: OFF, A: OCC, B: OCC}),
        (["extended", "accented"], {N: EXT, S: OFF, A: OCC, B: OCC}),
        ([], {N: OFF, S: OFF, A: OFF, B: OFF}),
    ],
)
def test_table_rows(states: list[str], expected: dict[Situation, Choice]) -> None:
    """Requirements 8.3 to 8.7 and 8.12."""
    converted = convert_category(states, BOTH_ACT)
    assert _choices(converted) == expected
    assert converted.dark_only is True
    assert converted.arrive_or_clear is False
    assert converted.state_only_notice is False


def test_extended_and_sleep_example_with_extended_time_5() -> None:
    """Requirement 8.15."""
    converted = convert_category(["extended", "sleep"], BOTH_ACT, 5)
    assert converted.choices[N] == EXT
    assert converted.choices[S] == OCC


def test_unknown_states_are_ignored() -> None:
    """Design: values other than the four are ignored (8.2)."""
    converted = convert_category(["occupied", "dark", "bright", "movie"], BOTH_ACT)
    assert _choices(converted) == _choices(convert_category(["occupied"], BOTH_ACT))


def test_hidden_situation_values_are_converted() -> None:
    """Requirement 8.16: sleep and accented convert whatever entities exist."""
    config = {
        CONF_OVERHEAD_LIGHTS: ["light.a"],
        CONF_OVERHEAD_LIGHTS_STATES: ["sleep", "accented"],
    }
    rules = convert_feature_config(config, is_meta=False).feature_config[
        CONF_LIGHT_RULES
    ]
    choices = rules["categories"][CONF_OVERHEAD_LIGHTS]["choices"]
    assert choices == {
        "normal": "off",
        "sleep": "occupied",
        "accent": "occupied",
        "both": "occupied",
    }


@pytest.mark.parametrize(
    ("act_on", "arrive_or_clear", "notice", "all_off"),
    [
        (["occupancy", "state"], False, False, False),
        (["occupancy"], True, False, False),
        ([], False, False, True),
        (["state"], False, True, False),
        (["other"], False, False, True),
    ],
)
def test_act_on_values(
    act_on: list[str], arrive_or_clear: bool, notice: bool, all_off: bool
) -> None:
    """Requirements 8.8 to 8.11."""
    converted = convert_category(["occupied", "sleep"], act_on)
    assert converted.arrive_or_clear is arrive_or_clear
    assert converted.state_only_notice is notice
    assert converted.dark_only is True
    if all_off:
        assert set(converted.choices.values()) == {OFF}
    else:
        assert converted.choices[N] == OCC


def test_no_lights_gets_defaults() -> None:
    """Requirement 8.14: a category with no lights keeps the Requirement 7 defaults."""
    config = {
        CONF_SLEEP_LIGHTS: [],
        CONF_SLEEP_LIGHTS_STATES: ["occupied"],
        CONF_SLEEP_LIGHTS_ACT_ON: ["state"],
    }
    result = convert_feature_config(config, is_meta=False)
    settings, uncategorised = load_all(result.feature_config)
    assert (
        settings[CONF_SLEEP_LIGHTS].choices
        == default_category_settings(CONF_SLEEP_LIGHTS).choices
    )
    assert uncategorised is True
    assert result.state_only_categories == ()


def test_missing_old_keys_use_old_defaults() -> None:
    """Old schema defaults: overhead [occupied], others [], act on both."""
    config = {c: ["light.x"] for c in LIGHT_GROUP_CATEGORIES}
    settings, uncategorised = load_all(
        convert_feature_config(config, is_meta=False).feature_config
    )
    assert uncategorised is True
    assert dict(settings[CONF_OVERHEAD_LIGHTS].choices) == {
        N: OCC,
        S: OFF,
        A: OFF,
        B: OFF,
    }
    for category in (CONF_SLEEP_LIGHTS, CONF_ACCENT_LIGHTS, CONF_TASK_LIGHTS):
        assert set(settings[category].choices.values()) == {OFF}
    for category in LIGHT_GROUP_CATEGORIES:
        assert settings[category].dark_only is True
        assert settings[category].arrive_or_clear is False
        assert settings[category].lights == ("light.x",)


def test_old_schema_defaults_match_const() -> None:
    """The copied old defaults equal the old voluptuous schema in const.py."""
    assert dict(LIGHT_GROUP_FEATURE_SCHEMA({})) == OLD_SCHEMA_DEFAULTS


def test_meta_area_unchanged() -> None:
    """Requirement 8.17."""
    config = {CONF_OVERHEAD_LIGHTS: ["light.a"], CONF_OVERHEAD_LIGHTS_ACT_ON: ["state"]}
    result = convert_feature_config(config, is_meta=True)
    assert result == ConversionResult(config, ())
    assert CONF_LIGHT_RULES not in result.feature_config


def test_already_converted_unchanged_without_notices() -> None:
    """Requirement 8.18."""
    config = {
        CONF_OVERHEAD_LIGHTS: ["light.a"],
        CONF_OVERHEAD_LIGHTS_ACT_ON: ["state"],
        CONF_LIGHT_RULES: {"version": 1},
    }
    result = convert_feature_config(config, is_meta=False)
    assert result.feature_config == config
    assert result.state_only_categories == ()


def test_input_not_modified_and_old_keys_kept() -> None:
    """Requirement 8.19."""
    config = {
        CONF_OVERHEAD_LIGHTS: ["light.a"],
        CONF_OVERHEAD_LIGHTS_STATES: ["occupied"],
        CONF_OVERHEAD_LIGHTS_ACT_ON: ["state"],
        "something_else": 1,
    }
    before = copy.deepcopy(config)
    result = convert_feature_config(config, is_meta=False)
    assert config == before
    assert {
        k: v for k, v in result.feature_config.items() if k != CONF_LIGHT_RULES
    } == before
    assert result.state_only_categories == (CONF_OVERHEAD_LIGHTS,)


def test_converted_value_is_read_by_settings() -> None:
    """Requirement 8.20: the new key is what load_all reads."""
    config = {
        CONF_OVERHEAD_LIGHTS: ["light.a"],
        CONF_OVERHEAD_LIGHTS_STATES: ["extended"],
        CONF_OVERHEAD_LIGHTS_ACT_ON: ["occupancy"],
    }
    settings, _ = load_all(convert_feature_config(config, is_meta=False).feature_config)
    overhead = settings[CONF_OVERHEAD_LIGHTS]
    assert overhead.choices[N] == EXT
    assert overhead.arrive_or_clear is True
    assert overhead.dark_only is True


# ----------------------------------------------------------------------------
# Property 10: Conversion matches the old behaviour
# ----------------------------------------------------------------------------


def _area_states(presence: Presence, sleep: bool, accent: bool) -> list[str]:
    states = ["occupied", "dark"]
    if presence == Presence.EXTENDED:
        states.append("extended")
    if sleep:
        states.append("sleep")
    if accent:
        states.append("accented")
    return states


def _facts(presence: Presence, sleep: bool, accent: bool) -> AreaFacts:
    return AreaFacts(
        presence=presence,
        sleep=sleep,
        accent=accent,
        dark=True,
        has_sleep_entity=True,
        has_accent_entity=True,
        has_dark_entity=True,
        extended_time=5,
    )


def _settings(states: list[str], act_on: list[str]) -> CategorySettings:
    converted = convert_category(states, act_on)
    return CategorySettings(
        category=CONF_OVERHEAD_LIGHTS,
        lights=("light.a",),
        choices=converted.choices,
        dark_only=converted.dark_only,
        arrive_or_clear=converted.arrive_or_clear,
    )


def test_property_10_conversion_matches_old_behaviour() -> None:
    """Property 10: the old outcome equals evaluate_category on converted settings.

    **Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.10, 8.12, 8.15, 8.16**

    Lights are off before an arrival, so an old run with no `turn_on` call counts
    as off. A state change run is compared only where the old rules acted.
    """
    compared = 0
    for states in _subsets(OLD_STATES):
        for act_on in (BOTH_ACT, ["occupancy"]):
            settings = _settings(states, act_on)
            for presence, sleep, accent in itertools.product(
                (Presence.OCCUPIED, Presence.EXTENDED), (False, True), (False, True)
            ):
                area_states = _area_states(presence, sleep, accent)
                facts = _facts(presence, sleep, accent)

                # Arrival: every current state is new.
                calls = run_legacy(
                    assigned_states=states,
                    act_on=act_on,
                    area_states=area_states,
                    occupied=True,
                    new_states=[s for s in area_states if s != "dark"],
                )
                old_on = bool(calls) and calls[-1] == "turn_on"
                new_on = evaluate_category(settings, facts, Trigger.ARRIVED, None).on
                assert old_on == new_on, (states, act_on, area_states, calls)
                compared += 1

                # State change while occupied, when the old rules act on states.
                if act_on == BOTH_ACT:
                    changed = [s for s in area_states if s not in ("occupied", "dark")]
                    if not changed:
                        continue
                    calls = run_legacy(
                        assigned_states=states,
                        act_on=act_on,
                        area_states=area_states,
                        occupied=True,
                        new_states=changed,
                    )
                    if not calls:
                        continue
                    new_on = evaluate_category(settings, facts, Trigger.OTHER, None).on
                    assert (calls[-1] == "turn_on") == new_on, (
                        states,
                        area_states,
                        changed,
                        calls,
                    )
                    compared += 1
    assert compared > 100


# ----------------------------------------------------------------------------
# Property 11: idempotent, keeps the old keys
# ----------------------------------------------------------------------------


def _random_old_config(rng: random.Random) -> dict:
    config: dict = {}
    for category in LIGHT_GROUP_CATEGORIES:
        if rng.random() < 0.8:
            config[category] = [
                f"light.{category}_{i}" for i in range(rng.randint(0, 3))
            ]
        if rng.random() < 0.8:
            config[STATES_KEY[category]] = rng.sample(
                OLD_STATES + ["dark", "bright"], rng.randint(0, 5)
            )
        if rng.random() < 0.8:
            config[ACT_ON_KEY[category]] = rng.sample(
                ["occupancy", "state", "junk"], rng.randint(0, 3)
            )
    if rng.random() < 0.5:
        config["unrelated"] = {"a": rng.randint(0, 9)}
    return config


def test_property_11_idempotent_and_keeps_old_keys() -> None:
    """Property 11.

    **Validates: Requirements 8.17, 8.18, 8.19, 8.20**
    """
    rng = random.Random(1102)
    for _ in range(300):
        config = _random_old_config(rng)
        before = copy.deepcopy(config)
        once = convert_feature_config(config, is_meta=False)
        twice = convert_feature_config(once.feature_config, is_meta=False)

        assert config == before
        assert CONF_LIGHT_RULES in once.feature_config
        for key, value in before.items():
            assert once.feature_config[key] == value
        assert twice.feature_config == once.feature_config
        assert twice.state_only_categories == ()

        meta = convert_feature_config(config, is_meta=True)
        assert meta.feature_config == before
        assert meta.state_only_categories == ()


# ----------------------------------------------------------------------------
# Property 12: Repairs notices match the state-only categories
# ----------------------------------------------------------------------------


def test_property_12_notices_match_state_only_categories() -> None:
    """Property 12.

    **Validates: Requirements 8.11, 9.1, 9.5, 9.6**
    """
    rng = random.Random(1203)
    for _ in range(300):
        config = _random_old_config(rng)
        result = convert_feature_config(config, is_meta=False)
        expected = []
        for category in LIGHT_GROUP_CATEGORIES:
            act_on = config.get(ACT_ON_KEY[category], ["occupancy", "state"])
            if config.get(category) and "state" in act_on and "occupancy" not in act_on:
                expected.append(category)
        assert list(result.state_only_categories) == expected
        assert len(set(result.state_only_categories)) == len(
            result.state_only_categories
        )
