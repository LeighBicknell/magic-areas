"""Tests for the light rules options form (form.py)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
import random

import pytest

from custom_components.magic_areas.const import LIGHT_GROUP_CATEGORIES
from custom_components.magic_areas.light_control.form import (
    ARRIVE_OR_CLEAR_HELP,
    ARRIVE_OR_CLEAR_LABEL,
    DARK_ONLY_HELP,
    DARK_ONLY_LABEL,
    SITUATION_HINT_NEITHER,
    SITUATION_HINT_NO_ACCENT,
    SITUATION_HINT_NO_SLEEP,
    UNCATEGORISED_LABEL,
    UNCATEGORISED_NONE_TEXT,
    FormContext,
    available_situations,
    build_schema,
    category_summary,
    choice_label,
    parse_submit,
    situation_hint,
    uncategorised_help,
)
from custom_components.magic_areas.light_control.settings import (
    default_category_settings,
)
from custom_components.magic_areas.light_control.types import Choice, Situation

from tests.light_rules.factories import make_settings


def make_ctx(**overrides) -> FormContext:
    """Make ctx."""
    values = {
        "has_sleep_entity": False,
        "has_accent_entity": False,
        "has_dark_entity": False,
        "extended_time": 5,
        "area_lights": ("light.a", "light.b"),
        "uncategorised_lights": (),
    }
    values.update(overrides)
    return FormContext(**values)


def _schema_keys(schema) -> dict:
    return {str(k): k for k in schema.schema}


def _section_fields(schema, category) -> set[str]:
    section_obj = schema.schema[_schema_keys(schema)[category]]
    return {str(k) for k in section_obj.schema.schema}


def test_summary_examples():
    """Summary examples."""
    ctx = make_ctx(has_dark_entity=True)
    settings = make_settings(
        lights=("light.a",),
        choices=dict.fromkeys(Situation, Choice.OFF)
        | {Situation.NORMAL: Choice.OCCUPIED},
        dark_only=True,
    )
    assert category_summary(settings, ctx) == "1 light · Normally: occupied · when dark"
    assert category_summary(make_settings(lights=()), ctx) == "no lights"
    two = make_settings(
        lights=("light.a", "light.b"),
        choices=dict.fromkeys(Situation, Choice.OFF)
        | {Situation.NORMAL: Choice.EXTENDED},
        dark_only=False,
        arrive_or_clear=True,
    )
    assert (
        category_summary(two, ctx)
        == "2 lights · Normally: after 5 min · arrive/clear only"
    )
    off = make_settings(choices=dict.fromkeys(Situation, Choice.OFF), dark_only=False)
    assert category_summary(off, ctx) == "1 light · always off"


def test_help_texts():
    """Help texts."""
    assert DARK_ONLY_LABEL == "Only on when it's dark"
    assert DARK_ONLY_HELP == "Turns these lights off when it gets bright."
    assert ARRIVE_OR_CLEAR_LABEL == (
        "Only switch when someone arrives or the room becomes clear"
    )
    assert "aren't switched on or off again" in ARRIVE_OR_CLEAR_HELP
    assert "dark or bright" in ARRIVE_OR_CLEAR_HELP
    assert uncategorised_help([]) == (
        "Every light in this area is in a category (as of when this form was opened)."
    )
    assert uncategorised_help(["Lamp", "Plug"]) == (
        "These lights aren't in any category (as of when this form was opened):"
        "\n\n- Lamp\n- Plug"
    )


_GROUP_SENTENCE = (
    "Turning it off also turns those lights off. "
    "To stop Magic Areas switching it, add it to Exclude entities in "
    "Basic area options."
)
_INTRO = "These lights aren't in any category (as of when this form was opened):"


def test_uncategorised_help_empty_ignores_groups():
    """Empty variant is used even when groups are passed."""
    assert uncategorised_help([], {"Grp": ("A",)}) == UNCATEGORISED_NONE_TEXT


def test_uncategorised_help_one_group():
    """A group line names its members and the Exclude entities advice."""
    text = uncategorised_help(["All lights"], {"All lights": ("Desk", "Lamp")})
    assert text == (
        f"{_INTRO}\n\n- All lights is a group of Desk, Lamp. {_GROUP_SENTENCE}"
    )


def test_uncategorised_help_two_groups():
    """Each group gets its own line."""
    text = uncategorised_help(["G1", "G2"], {"G1": ("A", "B"), "G2": ("C",)})
    assert text == (
        f"{_INTRO}\n\n"
        f"- G1 is a group of A, B. {_GROUP_SENTENCE}\n"
        f"- G2 is a group of C. {_GROUP_SENTENCE}"
    )


def test_uncategorised_help_member_without_friendly_name():
    """A member shown by entity id (no friendly name) is listed as given."""
    text = uncategorised_help(["Grp"], {"Grp": ("Desk", "light.no_name")})
    assert "- Grp is a group of Desk, light.no_name. " in text


def test_uncategorised_help_mix_of_plain_and_group():
    """Plain and group lights keep their order, one line each."""
    text = uncategorised_help(
        ["Lamp", "Grp", "Plug"], {"Grp": ("A", "B"), "Other": ("X",)}
    )
    assert text == (
        f"{_INTRO}\n\n- Lamp\n" f"- Grp is a group of A, B. {_GROUP_SENTENCE}\n- Plug"
    )


def test_uncategorised_empty_member_tuple_is_plain():
    """A group with no members is listed as a plain light."""
    assert uncategorised_help(["Grp"], {"Grp": ()}) == f"{_INTRO}\n\n- Grp"


def test_form_context_groups_default_empty():
    """FormContext.uncategorised_groups defaults to an empty mapping."""
    assert make_ctx().uncategorised_groups == {}


def test_uncategorised_label_matches_en_json():
    """The label in en.json equals the label constant of the form."""
    path = (
        Path(__file__).parents[2]
        / "custom_components"
        / "magic_areas"
        / "translations"
        / "en.json"
    )
    strings = json.loads(path.read_text(encoding="utf-8"))
    step = strings["options"]["step"]["feature_conf_light_groups"]
    assert step["data"]["uncategorised_off_when_clear"] == UNCATEGORISED_LABEL
    assert UNCATEGORISED_LABEL == (
        "Turn off lights that aren't in any category when the room becomes clear"
    )
    assert step["data_description"]["uncategorised_off_when_clear"] == (
        "{uncategorised_help}"
    )


def test_situation_hint_neither_entity():
    """No Sleep and no Accent entity gives the 'Sleep or Accent' line."""
    assert situation_hint(make_ctx()) == (
        "\n\nTo also choose what these lights do while Sleep or Accent is on, "
        "set a Sleep entity or an Accent entity in Advanced area state tracking."
    )
    assert SITUATION_HINT_NEITHER in situation_hint(make_ctx())


def test_situation_hint_sleep_only():
    """A Sleep entity and no Accent entity gives the 'Accent' line."""
    assert situation_hint(make_ctx(has_sleep_entity=True)) == (
        "\n\nTo also choose what these lights do while Accent is on, "
        "set an Accent entity in Advanced area state tracking."
    )
    assert SITUATION_HINT_NO_ACCENT in situation_hint(make_ctx(has_sleep_entity=True))


def test_situation_hint_accent_only():
    """An Accent entity and no Sleep entity gives the 'Sleep' line."""
    assert situation_hint(make_ctx(has_accent_entity=True)) == (
        "\n\nTo also choose what these lights do while Sleep is on, "
        "set a Sleep entity in Advanced area state tracking."
    )
    assert SITUATION_HINT_NO_SLEEP in situation_hint(make_ctx(has_accent_entity=True))


def test_situation_hint_both_entities_is_empty():
    """Both entities set gives an empty hint."""
    ctx = make_ctx(has_sleep_entity=True, has_accent_entity=True)
    assert situation_hint(ctx) == ""


def test_situation_hint_in_en_json_description():
    """en.json places the placeholder so an empty hint leaves no stray text."""
    path = (
        Path(__file__).parents[2]
        / "custom_components"
        / "magic_areas"
        / "translations"
        / "en.json"
    )
    strings = json.loads(path.read_text(encoding="utf-8"))
    description = strings["options"]["step"]["feature_conf_light_groups"]["description"]
    assert "{situation_hint}" in description
    assert description.endswith("{situation_hint}")
    empty = description.format(situation_hint="")
    assert empty == empty.rstrip()
    assert empty.endswith(".")
    assert "\n\n\n" not in empty
    both = make_ctx(has_sleep_entity=True)
    full = description.format(situation_hint=situation_hint(both))
    assert full.startswith(empty + "\n\n")
    assert full.endswith(".")
    assert full.count("\n\n") == 1


def test_choice_labels_use_extended_time():
    """Choice labels use extended time."""
    assert choice_label(Choice.OFF, 7) == "Off"
    assert choice_label(Choice.OCCUPIED, 7) == "On while occupied"
    assert choice_label(Choice.EXTENDED, 7) == "On once occupied for 7 min"
    assert choice_label(Choice.ALWAYS, 7) == "On, even when the room is clear"


def test_field_names_and_hidden_dropdowns():
    """Field names and hidden dropdowns."""
    schema = build_schema(make_ctx(), {}, True)
    keys = _schema_keys(schema)
    assert set(keys) == {*LIGHT_GROUP_CATEGORIES, "uncategorised_off_when_clear"}
    assert _section_fields(schema, "overhead_lights") == {
        "lights",
        "choice_normal",
        "arrive_or_clear",
    }
    full = build_schema(
        make_ctx(has_sleep_entity=True, has_accent_entity=True, has_dark_entity=True),
        {},
        True,
    )
    assert _section_fields(full, "task_lights") == {
        "lights",
        "choice_normal",
        "choice_sleep",
        "choice_accent",
        "choice_both",
        "dark_only",
        "arrive_or_clear",
    }


def test_schema_validates_submit():
    """Schema validates submit."""
    ctx = make_ctx(has_sleep_entity=True)
    schema = build_schema(ctx, {}, True)
    out = schema(
        {
            "overhead_lights": {"lights": ["light.a"], "choice_sleep": "always"},
            "sleep_lights": {},
            "accent_lights": {},
            "task_lights": {},
        }
    )
    assert out["overhead_lights"]["choice_sleep"] == "always"
    assert out["overhead_lights"]["choice_normal"] == "occupied"  # default
    assert out["uncategorised_off_when_clear"] is True


def test_parse_submit_example():
    """Parse submit example."""
    ctx = make_ctx(has_sleep_entity=True)
    current = {"overhead_lights": make_settings("overhead_lights")}
    parsed, uncat = parse_submit(
        {
            "overhead_lights": {
                "lights": ["light.a", "light.b"],
                "choice_normal": "extended",
                "choice_sleep": "off",
                "arrive_or_clear": True,
            },
            "uncategorised_off_when_clear": False,
        },
        ctx,
        current,
    )
    o = parsed["overhead_lights"]
    assert o.lights == ("light.a", "light.b")
    assert o.choices[Situation.NORMAL] is Choice.EXTENDED
    assert o.choices[Situation.SLEEP] is Choice.OFF
    assert o.arrive_or_clear is True
    assert uncat is False
    assert set(parsed) == set(LIGHT_GROUP_CATEGORIES)


def test_new_category_defaults():
    """New category defaults."""
    parsed, uncat = parse_submit({}, make_ctx(), {})
    assert uncat is True
    assert parsed["overhead_lights"].choices[Situation.NORMAL] is Choice.OCCUPIED
    assert parsed["sleep_lights"].choices[Situation.SLEEP] is Choice.OCCUPIED
    assert parsed["accent_lights"].choices[Situation.BOTH] is Choice.OCCUPIED
    assert all(c is Choice.OFF for c in parsed["task_lights"].choices.values())
    assert parsed["task_lights"].dark_only is True


def test_new_category_gets_settings_defaults():
    """A new category in the form gets exactly default_category_settings."""
    parsed, _ = parse_submit({}, make_ctx(), {})
    for category in LIGHT_GROUP_CATEGORIES:
        assert parsed[category] == default_category_settings(category)


# Feature: magic-areas-light-rules, Property 13: Form keeps hidden values
def _random_settings(rng: random.Random, category: str):
    return make_settings(
        category,
        lights=tuple(rng.sample(["light.a", "light.b", "light.c"], rng.randint(0, 3))),
        choices={s: rng.choice(list(Choice)) for s in Situation},
        dark_only=rng.random() < 0.5,
        arrive_or_clear=rng.random() < 0.5,
    )


def _submit_everything(rng: random.Random, ctx: FormContext) -> dict:
    """Build a submit that sets every field the form could show to random values."""
    data = {}
    for category in LIGHT_GROUP_CATEGORIES:
        section_data = {
            "lights": ["light.a"],
            "arrive_or_clear": rng.random() < 0.5,
        }
        for situation in Situation:
            section_data[f"choice_{situation.value}"] = rng.choice(list(Choice)).value
        section_data["dark_only"] = rng.random() < 0.5
        data[category] = section_data
    return data


@pytest.mark.parametrize(
    ("has_sleep", "has_accent", "has_dark"),
    list(itertools.product([False, True], repeat=3)),
)
def test_property_13_form_keeps_hidden_values(has_sleep, has_accent, has_dark):
    """Property 13 form keeps hidden values."""
    ctx = make_ctx(
        has_sleep_entity=has_sleep,
        has_accent_entity=has_accent,
        has_dark_entity=has_dark,
    )
    shown = available_situations(ctx)
    expected = {Situation.NORMAL}
    if has_sleep:
        expected.add(Situation.SLEEP)
    if has_accent:
        expected.add(Situation.ACCENT)
    if has_sleep and has_accent:
        expected.add(Situation.BOTH)
    assert set(shown) == expected
    assert shown[0] is Situation.NORMAL

    rng = random.Random(13)
    for _ in range(200):
        current = {c: _random_settings(rng, c) for c in LIGHT_GROUP_CATEGORIES}
        user_input = _submit_everything(rng, ctx)
        parsed, _ = parse_submit(user_input, ctx, current)
        for category in LIGHT_GROUP_CATEGORIES:
            for situation in Situation:
                if situation in shown:
                    sent = user_input[category][f"choice_{situation.value}"]
                    assert parsed[category].choices[situation].value == sent
                else:
                    assert (
                        parsed[category].choices[situation]
                        == current[category].choices[situation]
                    )
            if not has_dark:
                assert parsed[category].dark_only == current[category].dark_only
            else:
                assert parsed[category].dark_only == user_input[category]["dark_only"]


# Feature: magic-areas-light-rules, Property 14: Category summary
@pytest.mark.parametrize("seed", [14])
def test_property_14_category_summary(seed):
    """Property 14 category summary."""
    rng = random.Random(seed)
    for _ in range(200):
        ctx = make_ctx(
            has_sleep_entity=rng.random() < 0.5,
            has_accent_entity=rng.random() < 0.5,
            has_dark_entity=rng.random() < 0.5,
            extended_time=rng.randint(1, 30),
        )
        settings = _random_settings(rng, "overhead_lights")
        summary = category_summary(settings, ctx)
        if not settings.lights:
            assert summary == "no lights"
            continue
        assert summary.startswith(str(len(settings.lights)))
        names = {
            Situation.NORMAL: "Normally:",
            Situation.SLEEP: "Sleep:",
            Situation.ACCENT: "Accent:",
            Situation.BOTH: "Both:",
        }
        for situation in Situation:
            visible = situation in available_situations(ctx)
            on = settings.choices[situation] is not Choice.OFF
            assert (names[situation] in summary) == (visible and on)
