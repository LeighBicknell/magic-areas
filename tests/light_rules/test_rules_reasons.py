"""Tests for evaluate_area, manual_reason and the Reason text."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
import random

import pytest

from .factories import make_facts, make_settings
from custom_components.magic_areas.light_control.rules import (
    evaluate_area,
    evaluate_category,
    manual_reason,
)
from custom_components.magic_areas.light_control.types import (
    Choice,
    HeldResult,
    HowManual,
    ManualRecord,
    Presence,
    Situation,
    Trigger,
)

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 16, 22, 0, tzinfo=TZ)
TODAY_2114 = datetime(2026, 12, 16, 21, 14, tzinfo=TZ)


# pylint: disable-next=too-many-positional-arguments
def _run(
    categories, facts=None, trigger=Trigger.OTHER, held=None, manual=None, on=True
):
    return evaluate_area(
        categories,
        facts or make_facts(),
        trigger,
        held or {},
        manual or {},
        light_control_on=on,
        now=NOW,
        tz=TZ,
    )


def _reason(result, light):
    return result.lights[light].reason


def test_on_reason_example():
    """On reason example."""
    task = make_settings("task_lights", choices={Situation.NORMAL: Choice.OCCUPIED})
    result = _run([task])
    decision = result.lights["light.task_lights_1"]
    assert decision.state is True
    assert decision.reason == "On: Task lights (Normally: on while occupied)"


def test_on_reason_sleep_and_extended_phrases():
    """On reason sleep and extended phrases."""
    cat = make_settings("sleep_lights", choices={Situation.BOTH: Choice.EXTENDED})
    facts = make_facts(
        presence=Presence.EXTENDED,
        sleep=True,
        accent=True,
        has_sleep_entity=True,
        has_accent_entity=True,
        extended_time=5,
    )
    assert (
        _reason(_run([cat], facts), "light.sleep_lights_1")
        == "On: Sleep lights (Sleep and Accent: on once occupied for 5 min)"
    )
    cat = make_settings("accent_lights", choices={Situation.ACCENT: Choice.ALWAYS})
    facts = make_facts(presence=Presence.CLEAR, accent=True, has_accent_entity=True)
    assert (
        _reason(_run([cat], facts), "light.accent_lights_1")
        == "On: Accent lights (Accent: on, even when the room is clear)"
    )


def test_off_by_choice_example():
    """Off by choice example."""
    cat = make_settings("overhead_lights", choices={Situation.SLEEP: Choice.OFF})
    facts = make_facts(sleep=True, has_sleep_entity=True)
    decision = _run([cat], facts).lights["light.overhead_lights_1"]
    assert decision.state is False
    assert (
        decision.reason
        == "Off: no category turns it on (Overhead lights: Off while Sleep is on)"
    )


@pytest.mark.parametrize(
    ("sleep", "accent", "phrase"),
    [
        (False, False, "Off normally"),
        (False, True, "Off while Accent is on"),
        (True, True, "Off while Sleep and Accent are both on"),
    ],
)
def test_off_situation_phrases(sleep, accent, phrase):
    """Off situation phrases."""
    cat = make_settings(choices=dict.fromkeys(Situation, Choice.OFF))
    facts = make_facts(
        sleep=sleep, accent=accent, has_sleep_entity=True, has_accent_entity=True
    )
    assert (
        _reason(_run([cat], facts), "light.overhead_lights_1")
        == f"Off: no category turns it on (Overhead lights: {phrase})"
    )


def test_off_room_is_clear():
    """Off room is clear."""
    cat = make_settings("task_lights")
    facts = make_facts(presence=Presence.CLEAR)
    assert (
        _reason(_run([cat], facts), "light.task_lights_1")
        == "Off: no category turns it on (Task lights: On while occupied (room is clear))"
    )


def test_off_extended_not_reached():
    """Off extended not reached."""
    cat = make_settings(choices={Situation.NORMAL: Choice.EXTENDED})
    facts = make_facts(presence=Presence.OCCUPIED, extended_time=7)
    assert _reason(_run([cat], facts), "light.overhead_lights_1") == (
        "Off: no category turns it on (Overhead lights: "
        "On once occupied for 7 min (not occupied that long yet))"
    )


def test_dark_gate_example():
    """Dark gate example."""
    cat = make_settings(dark_only=True)
    facts = make_facts(has_dark_entity=True, dark=False)
    decision = _run([cat], facts).lights["light.overhead_lights_1"]
    assert decision.state is False
    assert decision.reason == "Off: Overhead lights only on when it's dark"


@pytest.mark.parametrize(
    ("trigger", "word"), [(Trigger.ARRIVED, "occupied"), (Trigger.CLEARED, "clear")]
)
def test_held_reason(trigger, word):
    """Held reason."""
    cat = make_settings("task_lights", arrive_or_clear=True)
    held = {"task_lights": HeldResult(on=True, trigger=trigger)}
    result = _run([cat], held=held)
    decision = result.lights["light.task_lights_1"]
    assert decision.state is True
    assert decision.reason == (
        f"On: Kept since the room became {word} (Task lights: only switch when "
        "someone arrives or the room becomes clear)"
    )


def test_held_off_reason():
    """Held off reason."""
    cat = make_settings("task_lights", arrive_or_clear=True)
    held = {"task_lights": HeldResult(on=False, trigger=Trigger.CLEARED)}
    decision = _run([cat], held=held).lights["light.task_lights_1"]
    assert decision.state is False
    assert decision.reason.startswith("Off: Kept since the room became clear (")


def test_new_held_returned_on_arrival():
    """New held returned on arrival."""
    cat = make_settings("task_lights", arrive_or_clear=True)
    other = make_settings("overhead_lights")
    result = _run([cat, other], trigger=Trigger.ARRIVED)
    assert result.held == {"task_lights": HeldResult(True, Trigger.ARRIVED)}


@pytest.mark.parametrize(
    ("how", "text"),
    [
        (HowManual.OFF, "switched off by hand"),
        (HowManual.ON, "switched on by hand"),
        (HowManual.MARKED, "set to manual"),
    ],
)
def test_manual_reason(how, text):
    """Manual reason."""
    record = ManualRecord(since=TODAY_2114, how=how)
    assert manual_reason(record, NOW, TZ) == f"Manual since 21:14 ({text})"


def test_manual_reason_other_day_and_zone():
    """Manual reason other day and zone."""
    since = datetime(2026, 12, 15, 20, 14, tzinfo=UTC)  # 21:14 in TZ
    record = ManualRecord(since=since, how=HowManual.OFF)
    assert (
        manual_reason(record, NOW, TZ)
        == "Manual since 15 Dec 21:14 (switched off by hand)"
    )


def test_manual_light_gets_no_decision():
    """Manual light gets no decision."""
    cat = make_settings(lights=("light.a", "light.b"))
    record = ManualRecord(since=TODAY_2114, how=HowManual.OFF)
    result = _run([cat], manual={"light.a": record})
    assert result.lights["light.a"].state is None
    assert (
        result.lights["light.a"].reason == "Manual since 21:14 (switched off by hand)"
    )
    assert result.lights["light.b"].state is True


def test_light_control_off():
    """Light control off."""
    cat = make_settings(lights=("light.a", "light.b"))
    record = ManualRecord(since=TODAY_2114, how=HowManual.OFF)
    result = _run([cat], manual={"light.a": record}, on=False)
    for decision in result.lights.values():
        assert decision.state is None
        assert decision.reason == "Light control is off"


def test_shared_light_any_on_wins_and_names_only_on_categories():
    """Shared light any on wins and names only on categories."""
    on_cat = make_settings("task_lights", lights=("light.x",))
    off_cat = make_settings(
        "overhead_lights",
        lights=("light.x",),
        choices={Situation.NORMAL: Choice.OFF},
    )
    decision = _run([off_cat, on_cat]).lights["light.x"]
    assert decision.state is True
    assert decision.reason == "On: Task lights (Normally: on while occupied)"


def test_shared_light_off_names_every_category():
    """Shared light off names every category."""
    a = make_settings("overhead_lights", lights=("light.x",), dark_only=True)
    b = make_settings(
        "task_lights", lights=("light.x",), choices={Situation.NORMAL: Choice.OFF}
    )
    facts = make_facts(has_dark_entity=True, dark=False)
    decision = _run([a, b], facts).lights["light.x"]
    assert decision.state is False
    assert decision.reason == (
        "Off: no category turns it on (Overhead lights only on when it's dark; "
        "Task lights: Off normally)"
    )


def test_two_on_categories_joined():
    """Two on categories joined."""
    a = make_settings("overhead_lights", lights=("light.x",))
    b = make_settings("task_lights", lights=("light.x",))
    assert _reason(_run([a, b]), "light.x") == (
        "On: Overhead lights (Normally: on while occupied); "
        "Task lights (Normally: on while occupied)"
    )


def test_category_without_lights_contributes_nothing():
    """Category without lights contributes nothing."""
    cat = make_settings(lights=())
    assert _run([cat]).lights == {}


# Feature: magic-areas-light-rules, Property 5: Any category on wins, and the Reason agrees
def test_property_any_on_wins_and_reason_agrees():
    """Property any on wins and reason agrees."""
    rng = random.Random(5)
    names = ("overhead_lights", "sleep_lights", "accent_lights", "task_lights")
    pool = [f"light.l{i}" for i in range(5)]
    for _ in range(400):
        categories = [
            make_settings(
                name,
                lights=tuple(rng.sample(pool, rng.randint(0, 4))),
                choices={s: rng.choice(list(Choice)) for s in Situation},
                dark_only=rng.choice((False, True)),
                arrive_or_clear=rng.choice((False, True)),
            )
            for name in names
            if rng.random() < 0.8
        ]
        facts = make_facts(
            presence=rng.choice(list(Presence)),
            sleep=rng.choice((False, True)),
            accent=rng.choice((False, True)),
            dark=rng.choice((False, True)),
            has_sleep_entity=rng.choice((False, True)),
            has_accent_entity=rng.choice((False, True)),
            has_dark_entity=rng.choice((False, True)),
        )
        trigger = rng.choice(list(Trigger))
        held = {
            c.category: HeldResult(
                rng.choice((False, True)),
                rng.choice((Trigger.ARRIVED, Trigger.CLEARED)),
            )
            for c in categories
            if rng.random() < 0.5
        }
        result = _run(categories, facts, trigger, held)

        expected_lights = {light for c in categories for light in c.lights}
        assert set(result.lights) == expected_lights
        for light, decision in result.lights.items():
            members = [c for c in categories if light in c.lights]
            expected = any(
                evaluate_category(c, facts, trigger, held.get(c.category)).on
                for c in members
            )
            assert decision.state is expected
            assert decision.reason.startswith("On: " if expected else "Off: ")


# Feature: magic-areas-light-rules, Property 6: Manual lights and Light control off give no decision
def test_property_manual_and_control_off_give_no_decision():
    """Property manual and control off give no decision."""
    rng = random.Random(6)
    pool = [f"light.l{i}" for i in range(6)]
    for _ in range(200):
        categories = [
            make_settings(
                name,
                lights=tuple(rng.sample(pool, rng.randint(1, 4))),
                choices={s: rng.choice(list(Choice)) for s in Situation},
            )
            for name in ("overhead_lights", "task_lights")
        ]
        manual = {
            light: ManualRecord(TODAY_2114, rng.choice(list(HowManual)))
            for light in pool
            if rng.random() < 0.4
        }
        facts = make_facts(presence=rng.choice(list(Presence)))
        control_on = rng.choice((False, True))
        result = _run(categories, facts, manual=manual, on=control_on)
        for light, decision in result.lights.items():
            if not control_on:
                assert decision.state is None
                assert decision.reason == "Light control is off"
            elif light in manual:
                assert decision.state is None
                assert decision.reason == manual_reason(manual[light], NOW, TZ)
            else:
                assert decision.state is not None
