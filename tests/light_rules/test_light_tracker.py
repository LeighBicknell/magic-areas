"""Tests of the LightTracker."""

# pylint: disable=protected-access,use-implicit-booleaness-not-comparison

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import random

from custom_components.magic_areas.light_control.tracker import (
    LightTracker,
    records_from_attr,
    records_to_attr,
)
from custom_components.magic_areas.light_control.types import (
    HowManual,
    ManualRecord,
    TrackerChange,
)

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def make_tracker() -> tuple[LightTracker, list[TrackerChange]]:
    """Make tracker."""
    tracker = LightTracker(now=lambda: T0)
    seen: list[TrackerChange] = []
    tracker.subscribe(seen.append)
    return tracker, seen


def test_mark_and_clear() -> None:
    """Mark and clear."""
    tracker, seen = make_tracker()
    assert tracker.mark(["light.a", "light.b"], HowManual.ON) == {"light.a", "light.b"}
    assert tracker.is_manual("light.a")
    assert tracker.get("light.a") == ManualRecord(since=T0, how=HowManual.ON)
    assert tracker.clear(["light.a", "light.c"]) == {"light.a"}
    assert not tracker.is_manual("light.a")
    assert [c.kind for c in seen] == ["marked", "cleared"]
    assert seen[1].lights == {"light.a"}


def test_remark_keeps_first_record() -> None:
    """Remark keeps first record."""
    tracker, seen = make_tracker()
    tracker.mark(["light.a"], HowManual.ON, since=T0)
    assert (
        tracker.mark(["light.a"], HowManual.OFF, since=T0 + timedelta(hours=1))
        == frozenset()
    )
    assert tracker.mark(["light.a"], HowManual.MARKED) == frozenset()
    assert tracker.get("light.a") == ManualRecord(since=T0, how=HowManual.ON)
    assert len(seen) == 1


def test_marked_record_is_replaced_by_real_change() -> None:
    """Marked record is replaced by real change."""
    tracker, seen = make_tracker()
    tracker.mark(["light.a"], HowManual.MARKED)
    later = T0 + timedelta(hours=1)
    assert tracker.mark(["light.a"], HowManual.OFF, since=later) == {"light.a"}
    assert tracker.get("light.a") == ManualRecord(since=later, how=HowManual.OFF)
    assert len(seen) == 2


def test_no_notification_when_nothing_changes() -> None:
    """No notification when nothing changes."""
    tracker, seen = make_tracker()
    assert tracker.clear(["light.a"]) == frozenset()
    assert tracker.clear_all() == frozenset()
    tracker.forget_except([])
    tracker.restore({})
    assert seen == []


def test_restore_unions_and_notifies() -> None:
    """Restore unions and notifies."""
    tracker, seen = make_tracker()
    tracker.mark(["light.a"], HowManual.ON)
    old = ManualRecord(since=T0 - timedelta(days=1), how=HowManual.OFF)
    tracker.restore({"light.a": old, "light.b": old})
    assert tracker.get("light.a").how is HowManual.ON
    assert tracker.get("light.b") == old
    assert seen[-1] == TrackerChange("restored", frozenset({"light.b"}))


def test_forget_except_drops_other_lights() -> None:
    """Forget except drops other lights."""
    tracker, seen = make_tracker()
    tracker.mark(["light.a", "light.b"], HowManual.ON)
    tracker.forget_except(["light.a"])
    assert set(tracker.snapshot()) == {"light.a"}
    assert seen[-1] == TrackerChange("cleared", frozenset({"light.b"}))


def test_unsubscribe() -> None:
    """Unsubscribe."""
    tracker, seen = make_tracker()
    unsubscribe = LightTracker().subscribe(lambda c: None)
    unsubscribe()
    unsubscribe()  # safe twice
    tracker._subscribers.clear()
    tracker.mark(["light.a"], HowManual.ON)
    assert seen == []


def test_snapshot_is_a_copy() -> None:
    """Snapshot is a copy."""
    tracker, _ = make_tracker()
    tracker.mark(["light.a"], HowManual.ON)
    tracker.snapshot().clear()
    assert tracker.is_manual("light.a")


def test_records_from_attr_drops_bad_entries() -> None:
    """Records from attr drops bad entries."""
    good = {"since": "2026-12-15T21:14:03+00:00", "how": "off"}
    value = {
        "light.a": good,
        "light.b": {"since": "nonsense", "how": "off"},
        "light.c": {"since": good["since"], "how": "sideways"},
        "light.d": "x",
        "light.e": {"since": "2026-12-15T21:14:03", "how": "on"},
    }
    records = records_from_attr(value)
    assert set(records) == {"light.a", "light.e"}
    assert records["light.e"].since.tzinfo is not None
    assert records_from_attr("bad") == {}
    assert records_from_attr(None) == {}


def test_property_17_manual_store_round_trip() -> None:
    """Property 17: Manual store round trip.

    **Validates: Requirements 14.7, 15.1, 15.2, 15.3, 15.7**
    """
    lights = [f"light.l{i}" for i in range(6)]
    hows = list(HowManual)
    for seed in range(200):
        rng = random.Random(seed)
        tracker = LightTracker(now=lambda: T0)
        for _ in range(rng.randint(0, 20)):
            chosen = rng.sample(lights, rng.randint(0, 4))
            if rng.random() < 0.6:
                since = T0 + timedelta(minutes=rng.randint(0, 500))
                tracker.mark(chosen, rng.choice(hows), since=since)
            else:
                tracker.clear(chosen)

        snapshot = tracker.snapshot()
        restored = LightTracker()
        restored.restore(records_from_attr(records_to_attr(snapshot)))
        assert restored.snapshot() == snapshot

        assert tracker.clear_all() == set(snapshot)
        assert tracker.snapshot() == {}
