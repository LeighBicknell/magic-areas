"""Tests for the light rules Manual override switches."""

# pylint: disable=protected-access

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
import itertools
import random
from types import SimpleNamespace
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockEntityPlatform

from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import SERVICE_TURN_OFF, SERVICE_TURN_ON, STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.magic_areas.const import (
    ATTR_MANUAL_LIGHTS,
    DATA_LIGHT_RUNTIME,
    MODULE_DATA,
    ChangeKind,
    ChangeOrigin,
)
from custom_components.magic_areas.light import GroupChange
from custom_components.magic_areas.light_control.tracker import LightTracker
from custom_components.magic_areas.light_control.types import HowManual
from custom_components.magic_areas.switch.manual import (
    RECORD_STRING_FIELDS,
    ChangeRecord,
    ManualOverrideSwitch,
    build_record,
)

from tests.light_rules.factories import FakeApplier, FakeTracker

# Pure function tests (copied from tests/test_light_manual_switch.py)
USER_ID = "0123456789abcdef0123456789abcdef"
STATES = (None, "on", "off", "unavailable", "unknown")
TIMES = (
    None,
    datetime(2026, 12, 12, 10, 30, tzinfo=UTC),
    datetime(2026, 7, 1, 23, 59, 59, 123456, tzinfo=timezone(timedelta(hours=-5))),
)
USER_IDS = (None, "", USER_ID)
USER_NAMES = (None, "Leigh")
KINDS = (ChangeKind.MANUAL, ChangeKind.IGNORED)


def _random_cases(count: int) -> list[tuple]:
    """Return seeded random cases: (kind, old, new, user_id, user_name, time, ctx)."""
    rng = random.Random(20261212)
    return [
        (
            rng.choice(KINDS),
            rng.choice(STATES),
            rng.choice(STATES),
            rng.choice(USER_IDS),
            rng.choice(USER_NAMES),
            rng.choice(TIMES),
            rng.random() < 0.9,
        )
        for _ in range(count)
    ]


# Full grid (2*5*5*3*2*3 = 900 cases) with context, plus seeded random cases.
BUILD_RECORD_CASES = [
    (*case, True)
    for case in itertools.product(KINDS, STATES, STATES, USER_IDS, USER_NAMES, TIMES)
] + _random_cases(100)


@pytest.mark.parametrize(
    ("kind", "old", "new", "user_id", "user_name", "when", "has_context"),
    BUILD_RECORD_CASES,
)
# pylint: disable-next=too-many-positional-arguments
def test_build_record_origin(
    kind, old, new, user_id, user_name, when, has_context
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 2.

    Requirements 5.2, 5.3, 5.4, 5.5, 6.4, 6.9: origin is user exactly when the
    context has a user id, user_name is present only then (and only when
    resolved), and the other fields come from the change.
    """
    context = Context(user_id=user_id or None) if has_context else None
    change = GroupChange(
        kind=kind, old_state=old, new_state=new, context=context, time=when
    )

    record = build_record(change, user_name)

    has_user = bool(has_context and user_id)
    assert record.origin == (ChangeOrigin.USER if has_user else ChangeOrigin.OTHER)
    assert record.user_name == (user_name if has_user else None)
    assert ("user_name" in record.as_dict()) == (has_user and user_name is not None)
    assert record.old_state == (old or "unknown")
    assert record.new_state == (new or "unknown")
    assert record.context_id == (context.id if context else "")

    parsed = dt_util.parse_datetime(record.timestamp)
    assert parsed is not None
    assert parsed.tzinfo is not None
    if when is not None:
        assert parsed == when


# Change_Record round trip and rejection
def _valid_records() -> list:
    """Return valid records: full grid of states, origins, users and offsets."""
    stamps = (
        "2026-12-12T10:30:00+00:00",
        "2026-07-01T23:59:59.123456-05:00",
        "2026-01-01T00:00:00+13:00",
    )
    return [
        ChangeRecord(
            timestamp=stamp,
            old_state=old,
            new_state=new,
            context_id=context_id,
            origin=origin,
            user_name=user_name,
        )
        for stamp, old, new, context_id, origin, user_name in itertools.product(
            stamps,
            STATES[1:],
            STATES[1:],
            ("", "01ABCDEF0123456789ABCDEF01"),
            tuple(ChangeOrigin),
            (None, "", "Leigh"),
        )
    ]


VALID_RECORDS = _valid_records()


@pytest.mark.parametrize("record", VALID_RECORDS)
def test_change_record_round_trip(record: ChangeRecord) -> None:
    """Feature: magic-areas-manual-override-switches, Property 3.

    Requirements 9.1, 9.2, 9.8: a valid record survives as_dict and from_dict
    unchanged, and as_dict holds only strings (restorable attribute data).
    """
    data = record.as_dict()
    assert all(isinstance(value, str) for value in data.values())
    assert ChangeRecord.from_dict(data) == record


GOOD = ChangeRecord(
    timestamp="2026-12-12T10:30:00+00:00",
    old_state="off",
    new_state="on",
    context_id="abc",
    origin=ChangeOrigin.USER,
    user_name="Leigh",
).as_dict()


def _without(key: str) -> dict:
    return {k: v for k, v in GOOD.items() if k != key}


def _with(**changes: Any) -> dict:
    return {**GOOD, **changes}


INVALID_VALUES = (
    [
        pytest.param(value, id=f"non-dict-{value!r}")
        for value in (None, "text", 5, 1.5, True, [], [GOOD], ("a",), set())
    ]
    + [pytest.param({}, id="empty-dict")]
    # Missing required fields.
    + [
        pytest.param(_without(key), id=f"missing-{key}")
        for key in ("timestamp", "old_state", "new_state", "context_id", "origin")
    ]
    # Wrong types for each string field, and for user_name.
    + [
        pytest.param(_with(**{key: bad}), id=f"{key}-{bad!r}")
        for key in ("timestamp", "old_state", "new_state", "context_id", "user_name")
        for bad in (5, 1.5, True, [], {}, b"x")
    ]
    + [
        pytest.param(_with(**{key: None}), id=f"{key}-None")
        for key in ("timestamp", "old_state", "new_state", "context_id")
    ]
    # Origin that is not a ChangeOrigin value.
    + [
        pytest.param(_with(origin=bad), id=f"origin-{bad!r}")
        for bad in ("robot", "", "USER", None, 1, [], ["user"])
    ]
    # Timestamps that do not parse or have no timezone.
    + [
        pytest.param(_with(timestamp=bad), id=f"timestamp-{bad!r}")
        for bad in (
            "",
            "not a time",
            "yesterday",
            "2026-12-12T10:30:00",
            "2026-12-12 10:30:00",
            "2026-12-12",
            "2026-13-45T10:30:00+00:00",
        )
    ]
)


@pytest.mark.parametrize("value", INVALID_VALUES)
def test_change_record_rejection(value: Any) -> None:
    """Feature: magic-areas-manual-override-switches, Property 3.

    Requirement 9.9: a restored value that is not a valid record (wrong type,
    missing field, unknown origin, naive or unparsable timestamp) is
    discarded, so from_dict returns None.
    """
    assert ChangeRecord.from_dict(value) is None


def _mutated_cases(count: int) -> list:
    """Seeded random corruptions of a valid record: each must be rejected."""
    rng = random.Random(20261213)
    junk = (None, 0, 3.5, [], {}, "", "robot", "2026-12-12T10:30:00")
    cases = []
    for _ in range(count):
        data = dict(rng.choice(VALID_RECORDS).as_dict())
        key = rng.choice(
            ("timestamp", "old_state", "new_state", "context_id", "origin")
        )
        if rng.random() < 0.4:
            del data[key]
        else:
            data[key] = rng.choice(
                [
                    j
                    for j in junk
                    if not (
                        isinstance(j, str)
                        and key in RECORD_STRING_FIELDS
                        and key not in ("timestamp", "origin")
                    )
                ]
            )
        cases.append(data)
    return cases


@pytest.mark.parametrize("value", _mutated_cases(100))
def test_change_record_rejection_random(value: dict) -> None:
    """Feature: magic-areas-manual-override-switches, Property 3.

    Requirement 9.9: seeded random corruption of one field of a valid record
    is always rejected.
    """
    assert ChangeRecord.from_dict(value) is None


# Switch behaviour tests: the real LightTracker, a stub area, the fake applier.

CATEGORY = "overhead_lights"
OTHER_CATEGORY = "task_lights"
LIGHTS = ("light.a", "light.b", "light.c")  # overhead
OTHER_LIGHTS = ("light.c", "light.d")  # task (light.c is shared)
UNAVAILABLE = "light.c"
ENTRY_ID = "entry1"


def make_area() -> SimpleNamespace:
    """Return the parts of a MagicArea that the switch reads."""
    config = {CATEGORY: list(LIGHTS), OTHER_CATEGORY: list(OTHER_LIGHTS)}
    all_lights = sorted({*LIGHTS, *OTHER_LIGHTS})
    return SimpleNamespace(
        name="Kitchen",
        slug="kitchen",
        id="kitchen",
        hass_config=SimpleNamespace(entry_id=ENTRY_ID),
        entities={"light": [{"entity_id": entity_id} for entity_id in all_lights]},
        feature_config=lambda _feature: config,
        is_meta=lambda: False,
    )


class Env:
    """The switches of one area on a tracker."""

    def __init__(self, hass: HomeAssistant, tracker: Any, applier: Any | None) -> None:
        """Store the parts."""
        self.hass = hass
        self.tracker = tracker
        self.applier = applier
        self.area = make_area()
        self.runtime = SimpleNamespace(tracker=tracker, coordinator=applier)
        self.switches: dict[str, ManualOverrideSwitch] = {}

    async def add(self, category: str = CATEGORY) -> ManualOverrideSwitch:
        """Add the Manual switch of a category."""
        switch = ManualOverrideSwitch(self.area, category)
        platform = MockEntityPlatform(self.hass, domain=SWITCH_DOMAIN)
        await platform.async_add_entities([switch])
        self.switches[category] = switch
        return switch

    def state(self, category: str = CATEGORY):
        """Return the state object of a category switch."""
        return self.hass.states.get(self.switches[category].entity_id)

    async def call(self, category: str, service: str) -> None:
        """Run the turn on or turn off of a category switch (as its service does)."""
        switch = self.switches[category]
        if service == SERVICE_TURN_ON:
            await switch.async_turn_on()
        else:
            await switch.async_turn_off()
        await self.hass.async_block_till_done()


def publish(hass: HomeAssistant, runtime: Any) -> None:
    """Make the runtime visible to the switches, as the light platform will."""
    hass.data.setdefault(MODULE_DATA, {}).setdefault(ENTRY_ID, {})[
        DATA_LIGHT_RUNTIME
    ] = runtime


async def make_env(hass: HomeAssistant, *, real: bool = True, coordinator: bool = True):
    """Return an Env with the runtime published."""
    tracker = LightTracker() if real else FakeTracker()
    env = Env(hass, tracker, FakeApplier() if coordinator else None)
    publish(hass, env.runtime)
    return env


async def test_not_on_without_runtime(hass: HomeAssistant) -> None:
    """Without a runtime the switch is off, lists nothing, and refuses to act."""
    env = Env(hass, LightTracker(), None)
    switch = await env.add()
    assert env.state().state == STATE_OFF
    assert env.state().attributes[ATTR_MANUAL_LIGHTS] == []
    for service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        with pytest.raises(HomeAssistantError):
            await env.call(CATEGORY, service)
    assert switch.hass is hass


async def test_runtime_arriving_later_is_picked_up(hass: HomeAssistant) -> None:
    """The switch subscribes when the runtime appears (on a service call)."""
    env = Env(hass, LightTracker(), FakeApplier())
    await env.add()
    publish(hass, env.runtime)
    await env.call(CATEGORY, SERVICE_TURN_ON)
    assert env.state().state == STATE_ON
    env.tracker.clear(["light.a"])  # now seen through the subscription
    await hass.async_block_till_done()
    assert env.state().attributes[ATTR_MANUAL_LIGHTS] == ["light.b", "light.c"]


async def test_state_mirrors_tracker(hass: HomeAssistant) -> None:
    """On when any category light is manual; attribute lists them (22.2, 22.6)."""
    env = await make_env(hass)
    await env.add()
    assert env.state().state == STATE_OFF

    env.tracker.mark(["light.b"], HowManual.ON)
    await hass.async_block_till_done()
    assert env.state().state == STATE_ON
    assert env.state().attributes[ATTR_MANUAL_LIGHTS] == ["light.b"]

    env.tracker.mark(["light.d"], HowManual.OFF)  # not in this category
    await hass.async_block_till_done()
    assert env.state().attributes[ATTR_MANUAL_LIGHTS] == ["light.b"]

    env.tracker.clear(["light.b"])
    await hass.async_block_till_done()
    assert env.state().state == STATE_OFF
    assert env.state().attributes[ATTR_MANUAL_LIGHTS] == []


async def test_turn_on_marks_all_lights_including_unavailable(
    hass: HomeAssistant,
) -> None:
    """Turn on marks every category light with MARKED and records the origin (22.4)."""
    env = await make_env(hass)
    hass.states.async_set(UNAVAILABLE, "unavailable")
    await env.add()
    await env.call(CATEGORY, SERVICE_TURN_ON)

    assert all(env.tracker.is_manual(light) for light in LIGHTS)
    assert env.tracker.get(UNAVAILABLE).how is HowManual.MARKED
    assert not env.tracker.is_manual("light.d")
    assert env.state().state == STATE_ON
    assert env.state().attributes["last_manual_change"]["origin"] == ChangeOrigin.SWITCH
    assert env.applier.calls == []  # turning on issues no command


async def test_turn_on_when_all_manual_keeps_record(hass: HomeAssistant) -> None:
    """Turning on with every light already manual changes nothing."""
    env = await make_env(hass)
    env.tracker.mark(LIGHTS, HowManual.ON)
    await env.add()
    await env.call(CATEGORY, SERVICE_TURN_ON)
    assert "last_manual_change" not in env.state().attributes
    assert env.tracker.get("light.a").how is HowManual.ON


async def test_turn_off_clears_lights_and_applies_rules(hass: HomeAssistant) -> None:
    """Turn off clears the category, also in other categories, then applies rules (22.5)."""
    env = await make_env(hass)
    env.tracker.mark([*LIGHTS, "light.d"], HowManual.ON)
    await env.add()
    await env.add(OTHER_CATEGORY)
    assert env.state(OTHER_CATEGORY).state == STATE_ON

    await env.call(CATEGORY, SERVICE_TURN_OFF)

    assert [light for light in LIGHTS if env.tracker.is_manual(light)] == []
    assert env.tracker.is_manual("light.d")
    assert env.state().state == STATE_OFF
    assert env.applier.calls == [False]
    # light.c is shared: the other category lost it but keeps light.d (22.7)
    assert env.state(OTHER_CATEGORY).state == STATE_ON
    assert env.state(OTHER_CATEGORY).attributes[ATTR_MANUAL_LIGHTS] == ["light.d"]


async def test_turn_off_without_coordinator_warns(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Without a coordinator the lights are still cleared and a warning is logged."""
    env = await make_env(hass, coordinator=False)
    env.tracker.mark(LIGHTS, HowManual.ON)
    await env.add()
    await env.call(CATEGORY, SERVICE_TURN_OFF)
    assert env.state().state == STATE_OFF
    assert "no coordinator" in caplog.text


async def test_works_on_fake_tracker(hass: HomeAssistant) -> None:
    """The switch only needs the TrackerLike methods."""
    env = await make_env(hass, real=False)
    await env.add()
    await env.call(CATEGORY, SERVICE_TURN_ON)
    assert ("mark", (LIGHTS, HowManual.MARKED, None)) in env.tracker.calls
    assert env.state().state == STATE_ON
    await env.call(CATEGORY, SERVICE_TURN_OFF)
    assert ("clear", LIGHTS) in env.tracker.calls
    assert env.state().state == STATE_OFF
    assert env.applier.call_count == 1


async def test_unsubscribes_on_remove(hass: HomeAssistant) -> None:
    """Removing the switch drops its tracker subscription."""
    env = await make_env(hass, real=False)
    switch = await env.add()
    assert env.tracker.subscriber_count == 1
    await switch.async_remove()
    assert env.tracker.subscriber_count == 0


async def test_manual_and_control_notices(hass: HomeAssistant) -> None:
    """Manual notices store the record; control notices refresh the state."""
    env = await make_env(hass)
    switch = await env.add()
    context = Context(user_id=None)
    switch._handle_change(
        GroupChange(
            kind=ChangeKind.MANUAL, old_state="off", new_state="on", context=context
        )
    )
    attrs = env.state().attributes["last_manual_change"]
    assert attrs["context_id"] == context.id
    assert attrs["origin"] == ChangeOrigin.OTHER

    env.tracker.mark(["light.a"], HowManual.ON)
    await hass.async_block_till_done()
    switch._handle_change(GroupChange(kind=ChangeKind.CONTROL))
    assert env.state().state == STATE_ON


# Property 22: manual switch state (seeded random manual sets and shared lights)


@pytest.mark.parametrize("seed", range(25))
async def test_property_manual_switch_state(hass: HomeAssistant, seed: int) -> None:
    """Feature: magic-areas-light-rules, Property 22.

    Requirements 22.2 to 22.5, 22.7: after any sequence of tracker changes and
    switch calls, each switch is on exactly when one of its lights is manual,
    lists exactly those lights, turn on makes all its lights manual, and turn
    off leaves none of its lights manual.
    """
    rng = random.Random(seed)
    env = await make_env(hass)
    categories = {CATEGORY: LIGHTS, OTHER_CATEGORY: OTHER_LIGHTS}
    for category in categories:
        await env.add(category)
    every_light = sorted({*LIGHTS, *OTHER_LIGHTS})

    for _ in range(12):
        action = rng.choice(("mark", "clear", "on", "off"))
        category = rng.choice(tuple(categories))
        if action == "mark":
            env.tracker.mark(rng.sample(every_light, rng.randint(1, 4)), HowManual.ON)
        elif action == "clear":
            env.tracker.clear(rng.sample(every_light, rng.randint(1, 4)))
        elif action == "on":
            await env.call(category, SERVICE_TURN_ON)
            assert all(env.tracker.is_manual(light) for light in categories[category])
        else:
            await env.call(category, SERVICE_TURN_OFF)
            assert not any(
                env.tracker.is_manual(light) for light in categories[category]
            )
        await hass.async_block_till_done()

        for name, lights in categories.items():
            manual = sorted(light for light in lights if env.tracker.is_manual(light))
            state = env.state(name)
            assert state.state == (STATE_ON if manual else STATE_OFF)
            assert state.attributes[ATTR_MANUAL_LIGHTS] == manual
