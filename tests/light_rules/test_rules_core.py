"""Tests for the situation, choice and category rules."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
import itertools
import random

import pytest

from .factories import make_facts, make_settings
from custom_components.magic_areas.light_control.rules import (
    CategoryWhy,
    changed_inputs,
    choice_result,
    evaluate_category,
    format_since,
    is_reset_point,
    select_situation,
    trigger_from_state_changes,
)
from custom_components.magic_areas.light_control.types import (
    Choice,
    HeldResult,
    Presence,
    Situation,
    Trigger,
)

BOOLS = (False, True)
PRESENCES = tuple(Presence)
CHOICES = tuple(Choice)
SITUATIONS = tuple(Situation)


def _expected_situation(sleep: bool, accent: bool) -> Situation:
    return {
        (False, False): Situation.NORMAL,
        (True, False): Situation.SLEEP,
        (False, True): Situation.ACCENT,
        (True, True): Situation.BOTH,
    }[(sleep, accent)]


# Feature: magic-areas-light-rules, Property 1: Exactly one situation
@pytest.mark.parametrize(
    ("sleep", "accent", "has_sleep", "has_accent", "dark", "has_dark", "presence"),
    list(itertools.product(BOOLS, BOOLS, BOOLS, BOOLS, BOOLS, BOOLS, PRESENCES)),
)
# pylint: disable-next=too-many-positional-arguments
def test_property_exactly_one_situation(
    sleep, accent, has_sleep, has_accent, dark, has_dark, presence
):
    """Sleep and Accent count only with their entity; the result is one Situation."""
    facts = make_facts(
        sleep=sleep,
        accent=accent,
        has_sleep_entity=has_sleep,
        has_accent_entity=has_accent,
        dark=dark,
        has_dark_entity=has_dark,
        presence=presence,
    )
    result = select_situation(facts)
    assert result in SITUATIONS
    assert result == _expected_situation(sleep and has_sleep, accent and has_accent)
    if not has_sleep:
        assert result in (Situation.NORMAL, Situation.ACCENT)
    if not has_accent:
        assert result in (Situation.NORMAL, Situation.SLEEP)


CHOICE_TABLE = {
    (Choice.OFF, Presence.CLEAR): False,
    (Choice.OFF, Presence.OCCUPIED): False,
    (Choice.OFF, Presence.EXTENDED): False,
    (Choice.OCCUPIED, Presence.CLEAR): False,
    (Choice.OCCUPIED, Presence.OCCUPIED): True,
    (Choice.OCCUPIED, Presence.EXTENDED): True,
    (Choice.EXTENDED, Presence.CLEAR): False,
    (Choice.EXTENDED, Presence.OCCUPIED): False,
    (Choice.EXTENDED, Presence.EXTENDED): True,
    (Choice.ALWAYS, Presence.CLEAR): True,
    (Choice.ALWAYS, Presence.OCCUPIED): True,
    (Choice.ALWAYS, Presence.EXTENDED): True,
}


# Feature: magic-areas-light-rules, Property 2: The Choice table, other Choices ignored, no lights gives off
@pytest.mark.parametrize(
    ("choice", "presence"), list(itertools.product(CHOICES, PRESENCES))
)
def test_property_choice_table(choice, presence):
    """choice_result follows the table of Requirement 2."""
    assert choice_result(choice, presence) is CHOICE_TABLE[(choice, presence)]


@pytest.mark.parametrize(
    ("sleep", "accent", "presence", "choice"),
    list(itertools.product(BOOLS, BOOLS, PRESENCES, CHOICES)),
)
def test_property_other_choices_ignored(sleep, accent, presence, choice):
    """Only the selected Situation's Choice counts, whatever the other three are."""
    facts = make_facts(
        sleep=sleep,
        accent=accent,
        has_sleep_entity=True,
        has_accent_entity=True,
        presence=presence,
    )
    selected = select_situation(facts)
    expected = CHOICE_TABLE[(choice, presence)]
    for others in itertools.product(CHOICES, repeat=3):
        choices = {selected: choice}
        for situation, other in zip(
            [s for s in SITUATIONS if s != selected], others, strict=True
        ):
            choices[situation] = other
        outcome = evaluate_category(
            make_settings(choices=choices), facts, Trigger.OTHER, None
        )
        assert outcome.on is expected
        assert outcome.held is None


@pytest.mark.parametrize(
    ("presence", "trigger", "arrive"),
    list(itertools.product(PRESENCES, tuple(Trigger), BOOLS)),
)
def test_property_no_lights_gives_off(presence, trigger, arrive):
    """A category without lights is off, even with ALWAYS and a held result."""
    settings = make_settings(
        lights=(),
        choices=dict.fromkeys(Situation, Choice.ALWAYS),
        arrive_or_clear=arrive,
    )
    outcome = evaluate_category(
        settings,
        make_facts(presence=presence),
        trigger,
        HeldResult(True, Trigger.ARRIVED),
    )
    assert outcome.on is False
    assert outcome.why == CategoryWhy.NO_LIGHTS
    assert outcome.held is None


# Feature: magic-areas-light-rules, Property 3: Dark gate
@pytest.mark.parametrize(
    ("dark_only", "has_dark", "dark", "presence", "choice"),
    list(itertools.product(BOOLS, BOOLS, BOOLS, PRESENCES, CHOICES)),
)
def test_property_dark_gate(dark_only, has_dark, dark, presence, choice):
    """The gate turns the category off only when ticked, with an entity, and bright."""
    facts = make_facts(presence=presence, dark=dark, has_dark_entity=has_dark)
    settings = make_settings(
        dark_only=dark_only, choices=dict.fromkeys(Situation, choice)
    )
    outcome = evaluate_category(settings, facts, Trigger.OTHER, None)
    gated = dark_only and has_dark and not dark
    if gated:
        assert outcome.on is False
        assert outcome.why == CategoryWhy.DARK_GATE
    else:
        assert outcome.on is CHOICE_TABLE[(choice, presence)]
        assert outcome.why != CategoryWhy.DARK_GATE


# Feature: magic-areas-light-rules, Property 4: Held result
@pytest.mark.parametrize(
    ("sleep", "accent", "dark", "presence", "choice", "held_on"),
    list(itertools.product(BOOLS, BOOLS, BOOLS, PRESENCES, CHOICES, BOOLS)),
)
# pylint: disable-next=too-many-positional-arguments
def test_property_held_result(sleep, accent, dark, presence, choice, held_on):
    """Held results are used only for Trigger OTHER while present."""
    facts = make_facts(
        sleep=sleep,
        accent=accent,
        dark=dark,
        presence=presence,
        has_sleep_entity=True,
        has_accent_entity=True,
        has_dark_entity=True,
    )
    held = HeldResult(held_on, Trigger.ARRIVED)
    for arrive in BOOLS:
        settings = make_settings(
            arrive_or_clear=arrive,
            dark_only=True,
            choices=dict.fromkeys(Situation, choice),
        )
        computed = evaluate_category(
            settings, facts, Trigger.OTHER, None
        )  # Requirement 4.5: no held, so computed
        assert computed.held is None
        assert computed.why != CategoryWhy.HELD

        other = evaluate_category(settings, facts, Trigger.OTHER, held)
        if arrive and presence != Presence.CLEAR:
            assert other.on is held_on
            assert other.why == CategoryWhy.HELD
            assert other.held is None
        else:
            assert other.on is computed.on
            assert other.why != CategoryWhy.HELD
            assert other.held is None

        for trigger in (Trigger.ARRIVED, Trigger.CLEARED):
            out = evaluate_category(settings, facts, trigger, held)
            assert out.on is computed.on
            if arrive:
                assert out.held == HeldResult(computed.on, trigger)
            else:
                assert out.held is None


# Feature: magic-areas-light-rules, Property 16: Reset points
@pytest.mark.parametrize(
    ("trigger", "presence", "changed"),
    [
        (t, p, frozenset(c))
        for t in Trigger
        for p in PRESENCES
        for r in range(4)
        for c in itertools.combinations(("sleep", "accent", "dark"), r)
    ],
)
def test_property_reset_points(trigger, presence, changed):
    """A reset point is a clear, or a changed input while clear."""
    expected = trigger == Trigger.CLEARED or (
        trigger == Trigger.OTHER and presence == Presence.CLEAR and bool(changed)
    )
    assert is_reset_point(trigger, make_facts(presence=presence), changed) is expected


# Feature: magic-areas-light-rules, Property 7: Manual time format
@pytest.mark.parametrize("seed", range(5))
def test_property_manual_time_format(seed):
    """format_since gives HH:MM for today and 'D Mon HH:MM' otherwise."""
    rng = random.Random(seed)
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    for _ in range(200):
        tz = timezone(timedelta(minutes=rng.randrange(-12 * 60, 14 * 60 + 1, 15)))
        base = datetime(2026, 1, 1, tzinfo=UTC)
        now = base + timedelta(minutes=rng.randrange(0, 365 * 24 * 60))
        # Half the cases fall within a day of now so both branches are common.
        if rng.random() < 0.5:
            since = now - timedelta(minutes=rng.randrange(0, 36 * 60))
        else:
            since = base + timedelta(minutes=rng.randrange(0, 365 * 24 * 60))
        result = format_since(since, now, tz)
        local = since.astimezone(tz)
        time_text = f"{local.hour:02d}:{local.minute:02d}"
        if local.date() == now.astimezone(tz).date():
            assert result == time_text
        else:
            assert result == f"{local.day} {months[local.month - 1]} {time_text}"


def test_format_since_examples():
    """Pin one example of each form."""
    tz = UTC
    now = datetime(2026, 12, 16, 8, 0, tzinfo=tz)
    assert format_since(datetime(2026, 12, 16, 21, 14, tzinfo=tz), now, tz) == "21:14"
    assert (
        format_since(datetime(2026, 12, 5, 9, 3, tzinfo=tz), now, tz) == "5 Dec 09:03"
    )


# Unit tests for the state strings


@pytest.mark.parametrize(
    ("new", "lost", "expected"),
    [
        (["occupied"], [], Trigger.ARRIVED),
        (["occupied", "dark", "sleep"], [], Trigger.ARRIVED),
        (["clear"], ["occupied"], Trigger.CLEARED),
        (["clear", "bright"], [], Trigger.CLEARED),
        ([], [], Trigger.OTHER),
        (["extended"], [], Trigger.OTHER),
        (["sleep"], [], Trigger.OTHER),
        ([], ["occupied"], Trigger.OTHER),
    ],
)
def test_trigger_from_state_changes(new, lost, expected):
    """Occupied gives arrived, clear gives cleared, everything else is other."""
    assert trigger_from_state_changes(new, lost) == expected


@pytest.mark.parametrize(
    ("new", "lost", "expected"),
    [
        ([], [], set()),
        (["sleep"], [], {"sleep"}),
        ([], ["sleep"], {"sleep"}),
        (["accented"], [], {"accent"}),
        (["dark"], [], {"dark"}),
        (["bright"], [], {"dark"}),
        (["dark"], ["bright"], {"dark"}),
        (["sleep", "accented", "bright"], ["dark"], {"sleep", "accent", "dark"}),
        (["occupied", "extended", "clear"], [], set()),
    ],
)
def test_changed_inputs(new, lost, expected):
    """Only sleep, accented, dark and bright count as inputs."""
    assert changed_inputs(new, lost) == frozenset(expected)
