"""Examples of the light rules builders and fakes."""

from __future__ import annotations

from custom_components.magic_areas.light_control.types import (
    Choice,
    HowManual,
    Presence,
    Situation,
    TrackerChange,
)

from .factories import FakeApplier, FakeTracker, make_facts, make_settings


def test_make_facts_defaults_and_overrides() -> None:
    facts = make_facts()
    assert facts.presence is Presence.OCCUPIED
    assert not facts.sleep
    assert make_facts(presence=Presence.CLEAR, dark=True).dark


def test_make_settings_fills_all_situations() -> None:
    settings = make_settings("task_lights", choices={Situation.SLEEP: Choice.OFF})
    assert settings.category == "task_lights"
    assert set(settings.choices) == set(Situation)
    assert settings.choices[Situation.SLEEP] is Choice.OFF
    assert settings.choices[Situation.NORMAL] is Choice.OCCUPIED
    assert make_settings(lights=["light.a", "light.b"]).lights == ("light.a", "light.b")


def test_fake_tracker_mark_clear_and_subscribe() -> None:
    tracker = FakeTracker()
    changes: list[TrackerChange] = []
    unsubscribe = tracker.subscribe(changes.append)

    assert tracker.mark(["light.a"], HowManual.ON) == {"light.a"}
    assert tracker.is_manual("light.a")
    assert tracker.mark(["light.a"], HowManual.ON) == frozenset()
    assert tracker.clear(["light.a", "light.b"]) == {"light.a"}
    assert [c.kind for c in changes] == ["marked", "cleared"]

    unsubscribe()
    tracker.mark(["light.c"], HowManual.OFF)
    assert len(changes) == 2
    assert tracker.subscriber_count == 0


def test_fake_applier_records_calls() -> None:
    applier = FakeApplier()
    applier.apply_rules()
    applier.apply_rules(refresh_held=True)
    assert applier.calls == [False, True]
