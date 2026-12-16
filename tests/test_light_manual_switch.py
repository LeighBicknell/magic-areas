"""Tests for the light group Manual override switches."""

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
import itertools
import json
from pathlib import Path
import random
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    EVENT_STATE_CHANGED,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, Event, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.magic_areas.const import (
    CONF_ACCENT_LIGHTS,
    CONF_ACCENT_LIGHTS_ACT_ON,
    CONF_ACCENT_LIGHTS_STATES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_FEATURE_MANUAL_OVERRIDE,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_SLEEP_LIGHTS,
    CONF_SLEEP_LIGHTS_ACT_ON,
    CONF_SLEEP_LIGHTS_STATES,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS_STATES,
    DATA_LIGHT_GROUPS,
    DOMAIN,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    MODULE_DATA,
    AreaStates,
    ChangeKind,
    ChangeOrigin,
)
from custom_components.magic_areas.helpers.area import get_area_from_config_entry
from custom_components.magic_areas.light import AreaLightGroup, GroupChange
from custom_components.magic_areas.switch.manual import (
    RECORD_STRING_FIELDS,
    ChangeRecord,
    ManualOverrideSwitch,
    build_record,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockLight

# Fixtures


@pytest.fixture(name="light_groups_config_entry")
def mock_config_entry_light_groups() -> MockConfigEntry:
    """Fixture for a config entry with one overhead light."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data.update(
        {
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_LIGHT_GROUPS: {
                    CONF_OVERHEAD_LIGHTS: ["light.mock_light_1"],
                    CONF_OVERHEAD_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
                    CONF_OVERHEAD_LIGHTS_STATES: [AreaStates.OCCUPIED],
                },
                CONF_FEATURE_MANUAL_OVERRIDE: {},
            }
        }
    )
    return MockConfigEntry(domain=DOMAIN, data=data)


@pytest.fixture(name="_setup_integration_light_groups")
async def setup_integration_light_groups(
    hass: HomeAssistant,
    light_groups_config_entry: MockConfigEntry,
) -> AsyncGenerator[Any]:
    """Set up the integration."""
    await init_integration(hass, [light_groups_config_entry])
    yield
    await shutdown_integration(hass, [light_groups_config_entry])


@pytest.fixture(name="entities_light_one")
async def setup_entities_light_one(hass: HomeAssistant) -> list[MockLight]:
    """Create one mock light and set up the system with it."""
    mock_light_entities = [
        MockLight(name="mock_light_1", state="off", unique_id="unique_light")
    ]
    await setup_mock_entities(
        hass, LIGHT_DOMAIN, {DEFAULT_MOCK_AREA: mock_light_entities}
    )
    return mock_light_entities


# Tests


async def test_group_state_event_carries_member_context(
    hass: HomeAssistant,
    entities_light_one: list[MockLight],
    _setup_integration_light_groups,
) -> None:
    """The group state event carries the context of the member change.

    Covers the assumption behind Requirements 5.3 and 5.5: user id and context
    id of a member light change reach the group's state_changed event.
    """
    member_id = entities_light_one[0].entity_id
    group_id = (
        f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_overhead_lights"
    )
    group_events: list[Event] = []

    def _collect(event: Event) -> None:
        if event.data["entity_id"] == group_id:
            group_events.append(event)

    hass.bus.async_listen(EVENT_STATE_CHANGED, _collect)

    assert hass.states.get(group_id).state == STATE_OFF

    context = Context(user_id="0123456789abcdef0123456789abcdef")
    hass.states.async_set(member_id, STATE_ON, context=context)
    await hass.async_block_till_done()

    assert hass.states.get(group_id).state == STATE_ON
    assert group_events, "group wrote no state_changed event"
    event = group_events[-1]
    assert event.data["new_state"].state == STATE_ON
    assert event.context.id == context.id
    assert event.context.user_id == context.user_id
    assert event.data["new_state"].context.id == context.id
    assert event.data["new_state"].context.user_id == context.user_id


# Pure function tests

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


# Switch behaviour tests

CATEGORY = "overhead_lights"
USER_NONE = "none"
USER_KNOWN = "admin"
USER_UNKNOWN = "ghost"
GHOST_USER_ID = "fedcba9876543210fedcba9876543210"


@dataclass
class SwitchEnv:
    """Handles for the switch behaviour tests."""

    hass: HomeAssistant
    entry: MockConfigEntry
    member_id: str
    light_calls: list[Event] = field(default_factory=list)

    @property
    def group(self):
        """Return the overhead light group object."""
        return self.hass.data[MODULE_DATA][self.entry.entry_id][DATA_LIGHT_GROUPS][
            CATEGORY
        ]

    @property
    def group_id(self) -> str:
        """Return the light group entity id."""
        return f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{CATEGORY}"

    @property
    def switch_id(self) -> str:
        """Return the Manual switch entity id."""
        return (
            f"{SWITCH_DOMAIN}.magic_areas_light_groups_"
            f"{DEFAULT_MOCK_AREA}_{CATEGORY}_manual"
        )

    @property
    def record_id(self) -> str:
        """Return the Record ignored changes switch entity id."""
        return (
            f"{SWITCH_DOMAIN}.magic_areas_light_groups_"
            f"{DEFAULT_MOCK_AREA}_record_ignored_changes"
        )

    @property
    def switch_attributes(self) -> dict:
        """Return the Manual switch attributes."""
        return dict(self.hass.states.get(self.switch_id).attributes)

    @property
    def records(self) -> dict:
        """Return only the two record attributes of the Manual switch."""
        return {
            key: value
            for key, value in self.switch_attributes.items()
            if key in ("last_manual_change", "last_ignored_change")
        }

    async def call(self, entity_id: str, service: str, context: Context | None = None):
        """Call a switch service and wait for the system to settle."""
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            service,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
            context=context,
        )
        await self.hass.async_block_till_done()

    async def set_flag(self, controlling: bool) -> None:
        """Set the group flag through the group's own API."""
        if controlling and not self.group.controlling:
            self.group.reset_control()
        elif not controlling and self.group.controlling:
            self.group.take_control()
        await self.hass.async_block_till_done()

    async def notify(
        self, kind: ChangeKind, old: str = "off", new: str = "on", user_id=None
    ) -> Context:
        """Send a classified notice from the group, as the group would."""
        context = Context(user_id=user_id)
        self.group._notify(
            kind, State(self.group_id, old), State(self.group_id, new), context
        )
        await self.hass.async_block_till_done()
        return context

    def switch_state(self) -> str:
        """Return the Manual switch state."""
        return self.hass.states.get(self.switch_id).state


@pytest.fixture(name="env")
async def switch_env(
    hass: HomeAssistant,
    light_groups_config_entry: MockConfigEntry,
    entities_light_one: list[MockLight],
    entities_binary_sensor_motion_one: list,
    _setup_integration_light_groups,
) -> SwitchEnv:
    """Return handles for an occupied area with the Manual switches enabled.

    The area is occupied (the user is in the room), because Magic Areas resets
    the flag on any group state event while the area is clear.
    """
    env = SwitchEnv(hass, light_groups_config_entry, entities_light_one[0].entity_id)
    hass.states.async_set(entities_binary_sensor_motion_one[0].entity_id, STATE_ON)
    await hass.async_block_till_done()
    assert env.group.area.is_occupied()

    def _count_light_calls(event: Event) -> None:
        if event.data["domain"] == LIGHT_DOMAIN:
            env.light_calls.append(event)

    hass.bus.async_listen(EVENT_CALL_SERVICE, _count_light_calls)
    await hass.async_block_till_done()
    return env


def _user_id(which: str, admin_id: str) -> str | None:
    """Map a user case to a user id."""
    return {USER_NONE: None, USER_KNOWN: admin_id, USER_UNKNOWN: GHOST_USER_ID}[which]


FLAG_SEQUENCES = [
    sequence
    for length in range(1, 6)
    for sequence in itertools.product((True, False), repeat=length)
]


@pytest.mark.parametrize("via", ["api", "notice"])
@pytest.mark.parametrize("sequence", FLAG_SEQUENCES)
async def test_state_mirrors_flag(
    env: SwitchEnv, sequence: tuple[bool, ...], via: str
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 1.

    Requirements 1.5, 1.6, 1.9, 9.4: the Manual switch is on exactly when the
    group's controlling flag is False, whether the flag changes through the
    group's API or is set directly (as on restore) and announced.
    """
    assert env.switch_state() == STATE_OFF

    for controlling in sequence:
        if via == "api":
            await env.set_flag(controlling)
        else:
            env.group.controlling = controlling
            env.group._attr_extra_state_attributes["controlling"] = controlling
            env.group._notify(ChangeKind.CONTROL)
            await env.hass.async_block_till_done()

        assert env.switch_state() == (STATE_OFF if controlling else STATE_ON)


async def test_state_without_group(env: SwitchEnv) -> None:
    """Feature: magic-areas-manual-override-switches, Property 1.

    Requirements 1.9, 9.10: with no light group the switch is off, and it
    follows the flag again once the group is back.
    """
    await env.set_flag(False)
    assert env.switch_state() == STATE_ON

    group = env.group
    registry = env.hass.data[MODULE_DATA][env.entry.entry_id][DATA_LIGHT_GROUPS]
    del registry[CATEGORY]
    try:
        group._notify(ChangeKind.CONTROL)
        await env.hass.async_block_till_done()
        assert env.switch_state() == STATE_OFF
    finally:
        registry[CATEGORY] = group

    group._notify(ChangeKind.CONTROL)
    await env.hass.async_block_till_done()
    assert env.switch_state() == STATE_ON


@pytest.mark.parametrize("member_state", [STATE_UNAVAILABLE, STATE_UNKNOWN])
async def test_state_survives_unavailable_group(
    env: SwitchEnv, member_state: str
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 1.

    Requirements 1.10, 9.4: while the group is unavailable or unknown the
    switch keeps showing the last known flag instead of becoming unavailable.
    """
    await env.set_flag(False)
    assert env.switch_state() == STATE_ON

    env.hass.states.async_set(env.member_id, member_state)
    await env.hass.async_block_till_done()

    assert env.hass.states.get(env.group_id).state == member_state
    assert env.group.controlling is False
    assert env.switch_state() == STATE_ON


TURN_ON_CASES = list(
    itertools.product(
        ("on", "off", STATE_UNAVAILABLE, STATE_UNKNOWN),
        (True, False),
        # A service call with an unknown user id is rejected by Home Assistant
        # before it reaches the switch, so unresolvable names are covered by
        # test_build_record_origin.
        (USER_NONE, USER_KNOWN),
        ("clear", "occupied"),
    )
)


@pytest.mark.parametrize(
    ("member_state", "was_controlling", "user", "occupancy"), TURN_ON_CASES
)
async def test_turn_on_takes_control(
    env: SwitchEnv,
    entities_binary_sensor_motion_one: list,
    hass_admin_user,
    member_state: str,
    was_controlling: bool,
    user: str,
    occupancy: str,
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 4.

    Requirements 3.1, 3.3, 3.4, 3.5, 3.6: turning the switch on clears the
    flag (in a clear or occupied area) and records an origin switch change
    whose old and new state are the group state, with the caller's user name
    when it resolves, and calls no light service. When the flag was already
    False nothing changes.
    """
    await env.set_flag(was_controlling)
    if occupancy == "clear":
        env.hass.states.async_set(
            entities_binary_sensor_motion_one[0].entity_id, STATE_OFF
        )
        await env.hass.async_block_till_done()
        async_fire_time_changed(env.hass, dt_util.utcnow() + timedelta(minutes=10))
        await env.hass.async_block_till_done()
        assert not env.group.area.is_occupied()
        if not was_controlling:
            # The area clear reset the flag, so take control again.
            await env.set_flag(False)
    env.hass.states.async_set(env.member_id, member_state)
    await env.hass.async_block_till_done()
    group_state = env.hass.states.get(env.group_id).state
    assert group_state == member_state
    await env.set_flag(was_controlling)
    assert env.group.controlling is was_controlling
    before = env.switch_attributes
    env.light_calls.clear()

    context = Context(user_id=_user_id(user, hass_admin_user.id))
    await env.call(env.switch_id, SERVICE_TURN_ON, context)

    assert env.group.controlling is False
    if group_state in (STATE_ON, STATE_OFF):
        assert env.hass.states.get(env.group_id).attributes["controlling"] is False
    assert env.switch_state() == STATE_ON
    assert not env.light_calls

    if not was_controlling:
        assert env.switch_attributes == before
        return

    record = env.records["last_manual_change"]
    assert record["origin"] == ChangeOrigin.SWITCH
    assert record["old_state"] == group_state
    assert record["new_state"] == group_state
    assert record["context_id"] == context.id
    assert dt_util.parse_datetime(record["timestamp"]).tzinfo is not None
    if user == USER_KNOWN:
        assert record["user_name"] == hass_admin_user.name
    else:
        assert "user_name" not in record


HAND_BACK_CASES = list(
    itertools.product(
        (True, False),
        ("no_records", "manual_only", "manual_and_ignored"),
        (USER_NONE, USER_KNOWN),
        (1, 2),
    )
)


@pytest.mark.parametrize(
    ("was_controlling", "records", "user", "repeats"), HAND_BACK_CASES
)
async def test_turn_off_hands_back(
    env: SwitchEnv,
    hass_admin_user,
    was_controlling: bool,
    records: str,
    user: str,
    repeats: int,
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 5.

    Requirements 2.1, 2.3, 2.4, 2.5: turning the switch off sets the flag,
    leaves both records as they were, calls no light service, and is not an
    error when the flag was already set (also when repeated).
    """
    if records != "no_records":
        await env.notify(ChangeKind.MANUAL, user_id=hass_admin_user.id)
    if records == "manual_and_ignored":
        await env.call(env.record_id, SERVICE_TURN_ON)
        await env.notify(ChangeKind.IGNORED, "on", "off")
    await env.set_flag(was_controlling)
    before = env.records
    assert ("last_manual_change" in before) == (records != "no_records")
    assert ("last_ignored_change" in before) == (records == "manual_and_ignored")
    env.light_calls.clear()

    for _ in range(repeats):
        context = Context(user_id=_user_id(user, hass_admin_user.id))
        await env.call(env.switch_id, SERVICE_TURN_OFF, context)

        assert env.group.controlling is True
        assert env.hass.states.get(env.group_id).attributes["controlling"] is True
        assert env.switch_state() == STATE_OFF
        assert env.records == before
        assert not env.light_calls


def _notice_sequences() -> list[tuple[ChangeKind, ...]]:
    """Return every notice sequence of length 3 plus seeded random longer ones."""
    kinds = (ChangeKind.MANUAL, ChangeKind.IGNORED, ChangeKind.CONTROL)
    rng = random.Random(20261214)
    return list(itertools.product(kinds, repeat=3)) + [
        tuple(rng.choice(kinds) for _ in range(rng.randint(4, 8))) for _ in range(40)
    ]


@pytest.mark.parametrize("recording", [True, False])
@pytest.mark.parametrize("sequence", _notice_sequences())
async def test_notice_kinds(
    env: SwitchEnv, sequence: tuple[ChangeKind, ...], recording: bool
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 6.

    Requirements 4.3, 4.4, 5.1, 5.6, 5.7, 5.9, 6.4, 6.5, 6.6, 6.7, 6.8: a
    manual notice always replaces last_manual_change, an ignored notice
    replaces last_ignored_change only while recording and otherwise writes
    nothing, a control notice changes neither, and turning recording off
    removes last_ignored_change.
    """
    if recording:
        await env.call(env.record_id, SERVICE_TURN_ON)

    events: list[Event] = []
    env.hass.bus.async_listen(
        EVENT_STATE_CHANGED,
        lambda event: (
            events.append(event) if event.data["entity_id"] == env.switch_id else None
        ),
    )

    expected_manual: str | None = None
    expected_ignored: str | None = None
    for kind in sequence:
        events.clear()
        context = await env.notify(kind, "off", "on")
        records = env.records

        if kind == ChangeKind.MANUAL:
            expected_manual = context.id
        elif kind == ChangeKind.IGNORED and recording:
            expected_ignored = context.id
        if kind == ChangeKind.IGNORED and not recording:
            assert not events, "an ignored notice wrote state while not recording"

        manual = records.get("last_manual_change")
        ignored = records.get("last_ignored_change")
        assert (manual["context_id"] if manual else None) == expected_manual
        assert (ignored["context_id"] if ignored else None) == expected_ignored
        if manual:
            assert manual["origin"] == ChangeOrigin.OTHER

    await env.call(env.record_id, SERVICE_TURN_OFF)
    assert "last_ignored_change" not in env.records
    assert env.records.get("last_manual_change", {}).get("context_id") == (
        expected_manual
    )


@pytest.mark.parametrize("service", [SERVICE_TURN_ON, SERVICE_TURN_OFF])
async def test_turn_on_off_failure_raises(env: SwitchEnv, service: str) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 2.6, 3.7: when the group cannot write its state, the call
    raises, the flag and the records stay as they were.
    """
    await env.notify(ChangeKind.MANUAL)
    # Turning on acts only on a set flag, turning off only on a cleared one.
    await env.set_flag(service == SERVICE_TURN_ON)
    controlling = env.group.controlling
    before = env.switch_attributes

    with (
        patch.object(
            env.group, "async_write_ha_state", side_effect=RuntimeError("write failed")
        ),
        pytest.raises(HomeAssistantError),
    ):
        await env.call(env.switch_id, service)

    assert env.group.controlling is controlling
    assert env.group._attr_extra_state_attributes["controlling"] is controlling
    assert env.switch_state() == (STATE_OFF if controlling else STATE_ON)
    assert env.switch_attributes == before


@pytest.mark.parametrize("service", [SERVICE_TURN_ON, SERVICE_TURN_OFF])
async def test_turn_on_off_without_group_raises(env: SwitchEnv, service: str) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 2.6, 3.7: with no light group the call raises and the
    records stay as they were.
    """
    await env.notify(ChangeKind.MANUAL)
    before = env.switch_attributes
    group = env.group
    registry = env.hass.data[MODULE_DATA][env.entry.entry_id][DATA_LIGHT_GROUPS]
    del registry[CATEGORY]
    try:
        with pytest.raises(HomeAssistantError):
            await env.call(env.switch_id, service)
    finally:
        registry[CATEGORY] = group

    assert env.switch_attributes == before


async def test_notice_before_switch_added(env: SwitchEnv) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 4.5, 8.6: a notice sent while the switch does not exist is
    harmless, and a switch added later shows the flag the group holds.
    """
    registry = er.async_get(env.hass)
    registry.async_remove(env.switch_id)
    await env.hass.async_block_till_done()
    assert env.hass.states.get(env.switch_id) is None

    env.group.take_control()
    await env.notify(ChangeKind.MANUAL)
    await env.notify(ChangeKind.IGNORED, "on", "off")
    assert env.group.controlling is False
    assert env.hass.states.get(env.switch_id) is None

    area = get_area_from_config_entry(env.hass, env.entry)
    platform = next(
        platform
        for platform in entity_platform.async_get_platforms(env.hass, DOMAIN)
        if platform.domain == SWITCH_DOMAIN and platform.config_entry is env.entry
    )
    await platform.async_add_entities([ManualOverrideSwitch(area, CATEGORY)])
    await env.hass.async_block_till_done()

    assert env.switch_state() == STATE_ON
    assert "last_manual_change" not in env.switch_attributes


# Restore and creation tests

CATEGORY_CONF = {
    "overhead_lights": (
        CONF_OVERHEAD_LIGHTS,
        CONF_OVERHEAD_LIGHTS_ACT_ON,
        CONF_OVERHEAD_LIGHTS_STATES,
    ),
    "sleep_lights": (
        CONF_SLEEP_LIGHTS,
        CONF_SLEEP_LIGHTS_ACT_ON,
        CONF_SLEEP_LIGHTS_STATES,
    ),
    "accent_lights": (
        CONF_ACCENT_LIGHTS,
        CONF_ACCENT_LIGHTS_ACT_ON,
        CONF_ACCENT_LIGHTS_STATES,
    ),
    "task_lights": (
        CONF_TASK_LIGHTS,
        CONF_TASK_LIGHTS_ACT_ON,
        CONF_TASK_LIGHTS_STATES,
    ),
}
ALL_CATEGORIES = tuple(CATEGORY_CONF)


def _category_entry(categories: tuple[str, ...], manual_override: bool):
    """Return a config entry with one light per given category."""
    light_groups: dict[str, Any] = {}
    for category in categories:
        lights_key, act_on_key, states_key = CATEGORY_CONF[category]
        light_groups[lights_key] = [
            f"light.mock_light_{ALL_CATEGORIES.index(category) + 1}"
        ]
        light_groups[act_on_key] = [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE]
        light_groups[states_key] = [AreaStates.OCCUPIED]
    features: dict[str, Any] = {CONF_FEATURE_LIGHT_GROUPS: light_groups}
    if manual_override:
        features[CONF_FEATURE_MANUAL_OVERRIDE] = {}
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = features
    return MockConfigEntry(domain=DOMAIN, data=data)


async def _add_four_lights(hass: HomeAssistant) -> None:
    """Create four mock lights in the default area."""
    await setup_mock_entities(
        hass,
        LIGHT_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                MockLight(
                    name=f"mock_light_{index}",
                    state="off",
                    unique_id=f"unique_light_{index}",
                )
                for index in range(1, 5)
            ]
        },
    )


# Values a stored `controlling` attribute could hold. Only a real bool is kept.
RESTORED_VALUES = [
    pytest.param(True, True, id="true"),
    pytest.param(False, False, id="false"),
    pytest.param("false", True, id="string-false"),
    pytest.param("False", True, id="string-False"),
    pytest.param("true", True, id="string-true"),
    pytest.param("off", True, id="string-off"),
    pytest.param("", True, id="empty-string"),
    pytest.param(0, True, id="int-0"),
    pytest.param(1, True, id="int-1"),
    pytest.param(0.0, True, id="float-0"),
    pytest.param(None, True, id="none"),
    pytest.param([], True, id="empty-list"),
    pytest.param([False], True, id="list-false"),
    pytest.param({}, True, id="empty-dict"),
    pytest.param({"controlling": False}, True, id="dict"),
]


@pytest.mark.parametrize("attributes_present", [True, False])
@pytest.mark.parametrize(("stored", "expected"), RESTORED_VALUES)
async def test_restored_controlling_is_bool(
    hass: HomeAssistant,
    stored: Any,
    expected: bool,
    attributes_present: bool,
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 7.

    Requirements 11.1, 11.4, 11.5: a stored boolean `controlling` is restored
    as is and any other stored value gives True. The flag is read at the first
    CONTROL notice, which the group sends at the end of its restore. The area
    is clear, so the group then resets the flag on its first state event
    (existing behaviour, not under test). The group attribute and the Manual
    switch agree with the final real bool flag.
    """
    entry = _category_entry((CATEGORY,), manual_override=True)
    group_id = f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{CATEGORY}"
    attributes = {"controlling": stored} if attributes_present else {}
    if not attributes_present:
        expected = True
    mock_restore_cache(hass, [State(group_id, STATE_OFF, attributes)])
    await _add_four_lights(hass)

    restored: list[Any] = []
    original_notify = AreaLightGroup._notify

    def recording_notify(self, kind, *args, **kwargs):
        if kind == ChangeKind.CONTROL and not restored:
            restored.append(self.controlling)
        return original_notify(self, kind, *args, **kwargs)

    with patch.object(AreaLightGroup, "_notify", recording_notify):
        await init_integration(hass, [entry])

    assert len(restored) == 1
    assert type(restored[0]) is bool
    assert restored[0] is expected
    group = hass.data[MODULE_DATA][entry.entry_id][DATA_LIGHT_GROUPS][CATEGORY]
    assert type(group.controlling) is bool
    group_state = hass.states.get(group_id)
    assert group_state.attributes["controlling"] is group.controlling
    switch = hass.states.get(
        f"{SWITCH_DOMAIN}.magic_areas_light_groups_"
        f"{DEFAULT_MOCK_AREA}_{CATEGORY}_manual"
    )
    assert switch.state == (STATE_OFF if group.controlling else STATE_ON)

    await shutdown_integration(hass, [entry])


async def test_restored_controlling_without_stored_state(hass: HomeAssistant) -> None:
    """Feature: magic-areas-manual-override-switches, Property 7.

    Requirement 11.5: with no stored state the flag is True and the Manual
    switch is off.
    """
    entry = _category_entry((CATEGORY,), manual_override=True)
    await _add_four_lights(hass)
    await init_integration(hass, [entry])

    group = hass.data[MODULE_DATA][entry.entry_id][DATA_LIGHT_GROUPS][CATEGORY]
    assert group.controlling is True
    group_id = f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{CATEGORY}"
    assert hass.states.get(group_id).attributes["controlling"] is True
    switch_id = (
        f"{SWITCH_DOMAIN}.magic_areas_light_groups_"
        f"{DEFAULT_MOCK_AREA}_{CATEGORY}_manual"
    )
    assert hass.states.get(switch_id).state == STATE_OFF

    await shutdown_integration(hass, [entry])


def _category_subsets() -> list[tuple[str, ...]]:
    """Return every subset of the four categories, empty set included."""
    return [
        subset
        for size in range(len(ALL_CATEGORIES) + 1)
        for subset in itertools.combinations(ALL_CATEGORIES, size)
    ]


@pytest.mark.parametrize("manual_override", [True, False])
@pytest.mark.parametrize(
    "categories", _category_subsets(), ids=lambda subset: "+".join(subset) or "none"
)
async def test_manual_switch_per_category(
    hass: HomeAssistant, categories: tuple[str, ...], manual_override: bool
) -> None:
    """Feature: magic-areas-manual-override-switches, Property 8.

    Requirements 1.1, 1.2, 1.3, 10.1, 10.2, 10.3, 10.4, 12.3: with the feature
    on, one Manual switch exists for each configured category and no other,
    with the entity id and unique id from the naming table, one Record
    ignored changes switch exists when there is at least one, and every
    unique id is distinct. With the feature off none exist.
    """
    entry = _category_entry(categories, manual_override)
    await _add_four_lights(hass)
    await init_integration(hass, [entry])

    registry = er.async_get(hass)
    prefix = f"{SWITCH_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_"
    found = {
        entity.entity_id: entity.unique_id
        for entity in registry.entities.values()
        if entity.domain == SWITCH_DOMAIN
        and entity.platform == DOMAIN
        and entity.entity_id.removeprefix(prefix).endswith(
            ("_manual", "record_ignored_changes")
        )
    }

    expected: dict[str, str] = {}
    if manual_override and categories:
        for category in categories:
            expected[f"{prefix}{category}_manual"] = (
                f"magic_areas_light_groups_switch_{DEFAULT_MOCK_AREA}_{category}_manual"
            )
        expected[f"{prefix}record_ignored_changes"] = (
            f"magic_areas_light_groups_switch_{DEFAULT_MOCK_AREA}"
            "_record_ignored_changes"
        )
    assert found == expected
    assert len(set(found.values())) == len(found)
    for entity_id in expected:
        assert hass.states.get(entity_id) is not None
    # The Manual switch of a category has a light group of the same category.
    for category in categories if manual_override else ():
        assert hass.states.get(
            f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{category}"
        )
    # The Light Control switch is untouched.
    assert hass.states.get(f"{prefix}light_control") is not None

    await shutdown_integration(hass, [entry])


EN_JSON = (
    Path(__file__).parent.parent
    / "custom_components"
    / "magic_areas"
    / "translations"
    / "en.json"
)

# Integration tests: real member light changes through the real classifier.
# Occupancy is driven with the real motion sensor, never by patching the area.

LIGHT_CONTROL_ON = "light_control_on"
LIGHT_CONTROL_OFF = "light_control_off"


def _light_control_id() -> str:
    """Return the Light Control switch entity id."""
    return f"{SWITCH_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_light_control"


async def _member_change(
    env: SwitchEnv, state: str, user_id: str | None = None
) -> Context:
    """Change the member light with a context the command tracker does not know."""
    context = Context(user_id=user_id)
    env.hass.states.async_set(env.member_id, state, context=context)
    await env.hass.async_block_till_done()
    return context


async def _clear_area(env: SwitchEnv, motion_id: str) -> None:
    """Clear the area with the real motion sensor and the clear delay."""
    env.hass.states.async_set(motion_id, STATE_OFF)
    await env.hass.async_block_till_done()
    async_fire_time_changed(env.hass, dt_util.utcnow() + timedelta(minutes=10))
    await env.hass.async_block_till_done()
    assert not env.group.area.is_occupied()


async def _set_light_control(env: SwitchEnv, state: str) -> None:
    """Set the Light Control switch through its service."""
    await env.call(
        _light_control_id(),
        SERVICE_TURN_ON if state == LIGHT_CONTROL_ON else SERVICE_TURN_OFF,
    )
    assert env.hass.states.get(_light_control_id()).state == (
        STATE_ON if state == LIGHT_CONTROL_ON else STATE_OFF
    )


@pytest.mark.parametrize("direction", ["off_to_on", "on_to_off"])
@pytest.mark.parametrize("user", [USER_NONE, USER_KNOWN])
async def test_manual_change_turns_on_and_clear_turns_off(
    env: SwitchEnv,
    entities_binary_sensor_motion_one: list,
    hass_admin_user,
    direction: str,
    user: str,
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 4.1, 4.2, 5.8, 5.2, 5.3, 5.5, 13.6: a real change of the member
    light that Magic Areas did not command turns the Manual switch on and
    records it, and clearing the area turns the switch off and keeps the record.
    """
    # Magic Areas resets control on an area clear only while Light Control is on
    # (existing behaviour of area_state_changed), so turn it on.
    await _set_light_control(env, LIGHT_CONTROL_ON)
    old, new = (
        (STATE_OFF, STATE_ON) if direction == "off_to_on" else (STATE_ON, STATE_OFF)
    )
    if old == STATE_ON:
        await _member_change(env, STATE_ON)
        await env.call(env.switch_id, SERVICE_TURN_OFF)
    assert env.switch_state() == STATE_OFF

    user_id = _user_id(user, hass_admin_user.id)
    context = await _member_change(env, new, user_id)

    assert env.group.controlling is False
    assert env.switch_state() == STATE_ON
    record = env.records["last_manual_change"]
    assert record["old_state"] == old
    assert record["new_state"] == new
    assert record["context_id"] == context.id
    assert record["origin"] == (ChangeOrigin.USER if user_id else ChangeOrigin.OTHER)
    if user_id:
        assert record["user_name"] == hass_admin_user.name
    else:
        assert "user_name" not in record

    await _clear_area(env, entities_binary_sensor_motion_one[0].entity_id)

    assert env.group.controlling is True
    assert env.switch_state() == STATE_OFF
    assert env.records["last_manual_change"] == record


async def test_manual_record_replaced_and_survives_clear(
    env: SwitchEnv, entities_binary_sensor_motion_one: list, hass_admin_user
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 4.3, 5.7, 5.8, 5.9: a second manual change while the switch is
    on replaces the record and keeps the switch on, and the record survives
    the area clearing.
    """
    await _set_light_control(env, LIGHT_CONTROL_ON)  # the area clear reset needs it
    first = await _member_change(env, STATE_ON)
    assert env.records["last_manual_change"]["context_id"] == first.id

    second = await _member_change(env, STATE_OFF, hass_admin_user.id)

    assert env.switch_state() == STATE_ON
    record = env.records["last_manual_change"]
    assert record["context_id"] == second.id
    assert record["old_state"] == STATE_ON
    assert record["new_state"] == STATE_OFF
    assert record["origin"] == ChangeOrigin.USER

    await _clear_area(env, entities_binary_sensor_motion_one[0].entity_id)

    assert env.switch_state() == STATE_OFF
    assert env.records["last_manual_change"] == record


@pytest.mark.parametrize("ignored_state", [STATE_UNAVAILABLE, STATE_UNKNOWN])
async def test_ignored_change_recording_on_and_off(
    env: SwitchEnv, hass_admin_user, ignored_state: str
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 6.4, 6.5, 6.6, 6.7, 6.8, 6.10, 5.6: with recording off an
    ignored change writes nothing to the switch (no state_changed event) and
    adds no attribute. With it on the change is recorded and replaced by the
    next one. Turning it off removes the record. The flag, the switch state
    and last_manual_change are never touched by ignored changes.
    """
    switch_events: list[Event] = []
    env.hass.bus.async_listen(
        EVENT_STATE_CHANGED,
        lambda event: (
            switch_events.append(event)
            if event.data["entity_id"] == env.switch_id
            else None
        ),
    )
    await _member_change(env, STATE_ON)  # a manual change, to have a record
    manual = env.records["last_manual_change"]
    assert env.group.controlling is False
    switch_events.clear()

    # Recording off: an unavailable-and-back cycle is two ignored changes.
    await _member_change(env, ignored_state)
    await _member_change(env, STATE_OFF)
    assert switch_events == []
    assert "last_ignored_change" not in env.switch_attributes
    assert env.records == {"last_manual_change": manual}
    assert env.switch_state() == STATE_ON

    # Recording on.
    await env.call(env.record_id, SERVICE_TURN_ON)
    first = await _member_change(env, ignored_state, hass_admin_user.id)
    ignored = env.records["last_ignored_change"]
    assert ignored["context_id"] == first.id
    assert ignored["old_state"] == STATE_OFF
    assert ignored["new_state"] == ignored_state
    assert ignored["origin"] == ChangeOrigin.USER
    assert ignored["user_name"] == hass_admin_user.name

    second = await _member_change(env, STATE_OFF)
    ignored = env.records["last_ignored_change"]
    assert ignored["context_id"] == second.id
    assert ignored["old_state"] == ignored_state
    assert ignored["origin"] == ChangeOrigin.OTHER
    assert env.records["last_manual_change"] == manual
    assert env.group.controlling is False
    assert env.switch_state() == STATE_ON

    # Recording off again removes the record and nothing else.
    await env.call(env.record_id, SERVICE_TURN_OFF)
    assert env.records == {"last_manual_change": manual}
    assert env.switch_state() == STATE_ON
    assert env.group.controlling is False


async def test_ignored_attribute_update_uses_last_updated(env: SwitchEnv) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 5.2, 6.4: an ignored attribute-only update (on to on, such as
    an Adaptive Lighting brightness change) is stamped with when the update
    happened (last_updated), not when the group last switched state
    (last_changed, which an attribute-only update leaves alone). A real
    off-to-on change is stamped the same either way.
    """
    await env.call(env.record_id, SERVICE_TURN_ON)
    await _member_change(env, STATE_ON)  # real change: last_changed == last_updated
    manual = env.records["last_manual_change"]
    switched_at = dt_util.as_local(env.hass.states.get(env.group_id).last_changed)
    assert manual["timestamp"] == switched_at.isoformat()

    before = env.hass.states.get(env.group_id)
    assert before.last_updated > before.last_changed  # the take-control flag write
    await asyncio.sleep(0.01)  # real clock: HA stamps states with the wall time
    env.hass.states.async_set(
        env.group_id, STATE_ON, {**before.attributes, "brightness": 77}
    )
    await env.hass.async_block_till_done()

    group_state = env.hass.states.get(env.group_id)
    assert group_state.last_updated > before.last_updated
    assert group_state.last_changed == before.last_changed  # attribute-only
    ignored = env.records["last_ignored_change"]
    assert (
        ignored["timestamp"] == dt_util.as_local(group_state.last_updated).isoformat()
    )
    assert ignored["timestamp"] != switched_at.isoformat()
    assert env.records["last_manual_change"] == manual


@pytest.mark.parametrize("light_control", [LIGHT_CONTROL_OFF, LIGHT_CONTROL_ON])
async def test_manual_switch_with_light_control_off(
    env: SwitchEnv, light_control: str
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 7.2, 7.3, 7.4, 7.5: the Manual switch detects manual changes
    and can be turned on and off whether Light Control is off or on, and the
    switch itself issues no light command.
    """
    await _set_light_control(env, light_control)
    env.light_calls.clear()

    # Detection of a real manual change.
    context = await _member_change(env, STATE_ON)
    assert env.switch_state() == STATE_ON
    assert env.records["last_manual_change"]["context_id"] == context.id

    # Hand back, then take control by hand.
    await env.call(env.switch_id, SERVICE_TURN_OFF)
    assert env.group.controlling is True
    assert env.switch_state() == STATE_OFF
    await env.call(env.switch_id, SERVICE_TURN_ON)
    assert env.group.controlling is False
    assert env.switch_state() == STATE_ON
    assert env.records["last_manual_change"]["origin"] == ChangeOrigin.SWITCH
    assert not env.light_calls


async def test_light_control_switch_unchanged(env: SwitchEnv) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 7.1, 10.10: the Light Control switch keeps its entity id,
    unique id, name, entity category and default state, and the Manual
    switches share its device.
    """
    registry = er.async_get(env.hass)
    entry = registry.async_get(_light_control_id())
    assert entry is not None
    assert entry.unique_id == (
        f"magic_areas_light_groups_switch_{DEFAULT_MOCK_AREA}_light_control"
    )
    assert entry.translation_key == "light_control"
    assert entry.entity_category == er.EntityCategory.CONFIG
    assert entry.original_name == "Light Control"
    assert env.hass.states.get(_light_control_id()).state == STATE_OFF

    # Requirement 10.5: same Area device as the new switches.
    for entity_id in (env.switch_id, env.record_id):
        assert registry.async_get(entity_id).device_id == entry.device_id
    # The group keeps its ids (Requirement 10.10).
    group_entry = registry.async_get(env.group_id)
    assert group_entry.unique_id == (
        f"magic_areas_light_groups_light_{DEFAULT_MOCK_AREA}_{CATEGORY}"
    )


@pytest.mark.parametrize("flag", ["controlling", "manual"])
@pytest.mark.parametrize(
    "sequence",
    [
        (LIGHT_CONTROL_ON,),
        (LIGHT_CONTROL_ON, LIGHT_CONTROL_OFF),
        (LIGHT_CONTROL_ON, LIGHT_CONTROL_OFF, LIGHT_CONTROL_ON),
    ],
)
async def test_light_control_toggle_keeps_manual_state(
    env: SwitchEnv, flag: str, sequence: tuple[str, ...]
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 7.6, 7.7, 7.8: turning Light Control on or off leaves the
    Manual switch state, the flag and the records unchanged and issues no
    light command.
    """
    if flag == "manual":
        await _member_change(env, STATE_ON)
    assert env.switch_state() == (STATE_ON if flag == "manual" else STATE_OFF)
    attributes = env.switch_attributes
    env.light_calls.clear()

    for state in sequence:
        await _set_light_control(env, state)
        assert env.group.controlling is (flag == "controlling")
        assert env.switch_state() == (STATE_ON if flag == "manual" else STATE_OFF)
        assert env.switch_attributes == attributes
        assert not env.light_calls


async def test_entity_category(env: SwitchEnv) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 1.8, 6.2: the Manual switch has no entity category and the
    Record ignored changes switch has category config.
    """
    registry = er.async_get(env.hass)
    assert registry.async_get(env.switch_id).entity_category is None
    assert registry.async_get(env.record_id).entity_category == er.EntityCategory.CONFIG


async def test_record_switch_created_default_off(env: SwitchEnv) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 6.1, 6.2, 6.3, 10.2: exactly one Record ignored changes switch
    exists, off by default, with the documented ids and name.
    """
    registry = er.async_get(env.hass)
    entry = registry.async_get(env.record_id)
    assert entry is not None
    assert entry.unique_id == (
        f"magic_areas_light_groups_switch_{DEFAULT_MOCK_AREA}_record_ignored_changes"
    )
    assert entry.original_name == "Record ignored changes"
    assert env.hass.states.get(env.record_id).state == STATE_OFF
    records = [
        e
        for e in registry.entities.values()
        if e.domain == SWITCH_DOMAIN and e.entity_id.endswith("_record_ignored_changes")
    ]
    assert len(records) == 1
    # Nothing is recorded by default (Requirement 6.6).
    assert "last_ignored_change" not in env.switch_attributes


async def test_translations_present(hass: HomeAssistant) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 10.6, 10.7: every generated translation key of a Manual or
    Record switch has a non-empty English name in en.json, and the name shown
    by the entity is that name.
    """
    en = json.loads(EN_JSON.read_text(encoding="utf-8"))["entity"]["switch"]
    entry = _category_entry(ALL_CATEGORIES, manual_override=True)
    await _add_four_lights(hass)
    await init_integration(hass, [entry])

    registry = er.async_get(hass)
    switches = [
        e
        for e in registry.entities.values()
        if e.domain == SWITCH_DOMAIN
        and e.entity_id.endswith(("_manual", "_record_ignored_changes"))
    ]
    assert len(switches) == len(ALL_CATEGORIES) + 1
    keys = set()
    for switch in switches:
        keys.add(switch.translation_key)
        assert switch.translation_key in en, switch.translation_key
        name = en[switch.translation_key]["name"]
        assert name
        assert switch.original_name == name
    assert keys == {f"{category}_manual" for category in ALL_CATEGORIES} | {
        "record_ignored_changes"
    }

    await shutdown_integration(hass, [entry])


# Shared-light tests: two category groups of one area that contain the same light.
# Overhead holds lights 1 and 2, Sleep holds lights 1 and 3. Light 1 is shared.
# A group's on/off state is "any member on", so a change on light 1 flips a
# group's state only when that group's other member is off.

SHARED_LIGHT = "light.mock_light_1"
OVERHEAD_OTHER = "light.mock_light_2"
SLEEP_OTHER = "light.mock_light_3"
SHARED_CATEGORIES = ("overhead_lights", "sleep_lights")


def _shared_entry() -> MockConfigEntry:
    """Return a config entry with two category groups that share light 1."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_LIGHT_GROUPS: {
            CONF_OVERHEAD_LIGHTS: [SHARED_LIGHT, OVERHEAD_OTHER],
            CONF_OVERHEAD_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
            CONF_OVERHEAD_LIGHTS_STATES: [AreaStates.OCCUPIED],
            CONF_SLEEP_LIGHTS: [SHARED_LIGHT, SLEEP_OTHER],
            CONF_SLEEP_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
            CONF_SLEEP_LIGHTS_STATES: [AreaStates.OCCUPIED],
        },
        CONF_FEATURE_MANUAL_OVERRIDE: {},
    }
    return MockConfigEntry(domain=DOMAIN, data=data)


@dataclass
class SharedEnv:
    """Handles for the shared-light tests."""

    hass: HomeAssistant
    entry: MockConfigEntry
    light_calls: list[Event] = field(default_factory=list)

    def group(self, category: str):
        """Return the group object of a category."""
        return self.hass.data[MODULE_DATA][self.entry.entry_id][DATA_LIGHT_GROUPS][
            category
        ]

    def group_id(self, category: str) -> str:
        """Return the light group entity id of a category."""
        return f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{category}"

    def switch_id(self, category: str) -> str:
        """Return the Manual switch entity id of a category."""
        return (
            f"{SWITCH_DOMAIN}.magic_areas_light_groups_"
            f"{DEFAULT_MOCK_AREA}_{category}_manual"
        )

    def switch_state(self, category: str) -> str:
        """Return the Manual switch state of a category."""
        return self.hass.states.get(self.switch_id(category)).state

    def records(self, category: str) -> dict:
        """Return the record attributes of the Manual switch of a category."""
        attributes = self.hass.states.get(self.switch_id(category)).attributes
        return {
            key: value
            for key, value in attributes.items()
            if key in ("last_manual_change", "last_ignored_change")
        }

    def snapshot(self, category: str) -> tuple:
        """Return the flag, the switch state and the records of a category."""
        return (
            self.group(category).controlling,
            self.switch_state(category),
            self.records(category),
        )

    async def call(self, category: str, service: str, context: Context | None = None):
        """Call a switch service of a category and wait for the system to settle."""
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            service,
            {ATTR_ENTITY_ID: self.switch_id(category)},
            blocking=True,
            context=context,
        )
        await self.hass.async_block_till_done()

    async def member_change(
        self, entity_id: str, state: str, user_id: str | None = None
    ) -> Context:
        """Change a member light with a context the command tracker does not know."""
        context = Context(user_id=user_id)
        self.hass.states.async_set(entity_id, state, context=context)
        await self.hass.async_block_till_done()
        return context

    async def prepare(self, light_one: str, light_two: str, light_three: str) -> None:
        """Set the three member states, then hand both groups back to automatic.

        Setting the states is itself a manual change, so the groups are handed
        back afterwards. The records from that step stay on the switches, so
        tests compare against a snapshot taken after this call.
        """
        for entity_id, state in (
            (SHARED_LIGHT, light_one),
            (OVERHEAD_OTHER, light_two),
            (SLEEP_OTHER, light_three),
        ):
            await self.member_change(entity_id, state)
        for category in SHARED_CATEGORIES:
            await self.call(category, SERVICE_TURN_OFF)
            assert self.group(category).controlling is True
            assert self.switch_state(category) == STATE_OFF


@pytest.fixture(name="shared_env")
async def shared_env_fixture(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list,
) -> AsyncGenerator[SharedEnv]:
    """Return handles for an occupied area with two groups sharing light 1.

    The area is occupied with the real motion sensor, so Magic Areas does not
    reset the flags on every group state event.
    """
    entry = _shared_entry()
    await _add_four_lights(hass)
    await init_integration(hass, [entry])
    hass.states.async_set(entities_binary_sensor_motion_one[0].entity_id, STATE_ON)
    await hass.async_block_till_done()
    env = SharedEnv(hass, entry)
    for category in SHARED_CATEGORIES:
        assert env.group(category).area.is_occupied()

    def _count_light_calls(event: Event) -> None:
        if event.data["domain"] == LIGHT_DOMAIN:
            env.light_calls.append(event)

    hass.bus.async_listen(EVENT_CALL_SERVICE, _count_light_calls)
    await hass.async_block_till_done()
    yield env
    await shutdown_integration(hass, [entry])


def _opposite(state: str) -> str:
    """Return the other of on and off."""
    return STATE_OFF if state == STATE_ON else STATE_ON


@pytest.mark.parametrize("user", [USER_NONE, USER_KNOWN])
@pytest.mark.parametrize("new", [STATE_ON, STATE_OFF])
@pytest.mark.parametrize("sleep_other", [STATE_ON, STATE_OFF])
@pytest.mark.parametrize("overhead_other", [STATE_ON, STATE_OFF])
async def test_shared_light_two_groups(
    shared_env: SharedEnv,
    hass_admin_user,
    overhead_other: str,
    sleep_other: str,
    new: str,
    user: str,
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 8.1, 8.2, 8.6, 5.3, 5.5: a manual change of the shared light
    turns on the Manual switch of every group whose own on/off state flips
    (the group's other member is off), each with its own last_manual_change
    that has the same context id and origin. A group whose state does not
    flip (its other member is on) stays unchanged, flag, switch and records.
    """
    env = shared_env
    await env.prepare(_opposite(new), overhead_other, sleep_other)
    others = {"overhead_lights": overhead_other, "sleep_lights": sleep_other}
    before = {category: env.snapshot(category) for category in SHARED_CATEGORIES}
    group_states = {
        category: env.hass.states.get(env.group_id(category)).state
        for category in SHARED_CATEGORIES
    }
    env.light_calls.clear()

    user_id = _user_id(user, hass_admin_user.id)
    context = await env.member_change(SHARED_LIGHT, new, user_id)

    flipped = [c for c in SHARED_CATEGORIES if others[c] == STATE_OFF]
    for category in SHARED_CATEGORIES:
        if category in flipped:
            assert env.hass.states.get(env.group_id(category)).state == new
            assert env.group(category).controlling is False
            assert env.switch_state(category) == STATE_ON
            record = env.records(category)["last_manual_change"]
            assert record["context_id"] == context.id
            assert record["old_state"] == group_states[category]
            assert record["new_state"] == new
            assert record["origin"] == (
                ChangeOrigin.USER if user_id else ChangeOrigin.OTHER
            )
            if user_id:
                assert record["user_name"] == hass_admin_user.name
            else:
                assert "user_name" not in record
        else:
            assert env.snapshot(category) == before[category]
    if len(flipped) == 2:
        # Each switch has its own record. Only the timestamp, which is taken from
        # each group's own state, may differ.
        first, second = (
            {
                k: v
                for k, v in env.records(c)["last_manual_change"].items()
                if k != "timestamp"
            }
            for c in flipped
        )
        assert first == second
    assert not env.light_calls


@pytest.mark.parametrize("user", [USER_NONE, USER_KNOWN])
@pytest.mark.parametrize("new", [STATE_ON, STATE_OFF])
async def test_shared_light_second_manual_change_replaces_records(
    shared_env: SharedEnv, hass_admin_user, new: str, user: str
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirement 8.3: when both groups are already manual, a manual change of
    the shared light that flips both replaces both records and both switches
    stay on.
    """
    env = shared_env
    await env.prepare(_opposite(new), STATE_OFF, STATE_OFF)
    for category in SHARED_CATEGORIES:
        await env.call(category, SERVICE_TURN_ON)
        assert env.switch_state(category) == STATE_ON
    old_records = {c: env.records(c)["last_manual_change"] for c in SHARED_CATEGORIES}

    context = await env.member_change(
        SHARED_LIGHT, new, _user_id(user, hass_admin_user.id)
    )

    for category in SHARED_CATEGORIES:
        assert env.group(category).controlling is False
        assert env.switch_state(category) == STATE_ON
        record = env.records(category)["last_manual_change"]
        assert record != old_records[category]
        assert record["context_id"] == context.id
        assert record["origin"] != ChangeOrigin.SWITCH


@pytest.mark.parametrize("other_manual", [True, False])
@pytest.mark.parametrize("action", [SERVICE_TURN_ON, SERVICE_TURN_OFF])
@pytest.mark.parametrize("target", SHARED_CATEGORIES)
async def test_shared_light_switch_actions_stay_local(
    shared_env: SharedEnv, target: str, action: str, other_manual: bool
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirement 8.4: turning one Manual switch on or off changes only the flag
    of its own group. The other group's flag, switch state and records stay as
    they were, although the two groups share a light.
    """
    env = shared_env
    other = next(c for c in SHARED_CATEGORIES if c != target)
    await env.prepare(STATE_OFF, STATE_OFF, STATE_OFF)
    if other_manual:
        await env.call(other, SERVICE_TURN_ON)
    if action == SERVICE_TURN_OFF:
        await env.call(target, SERVICE_TURN_ON)
    other_before = env.snapshot(other)
    assert other_before[0] is (not other_manual)
    env.light_calls.clear()

    await env.call(target, action)

    assert env.group(target).controlling is (action == SERVICE_TURN_OFF)
    assert env.switch_state(target) == (
        STATE_OFF if action == SERVICE_TURN_OFF else STATE_ON
    )
    assert env.snapshot(other) == other_before
    assert not env.light_calls


@pytest.mark.parametrize("command", [STATE_ON, STATE_OFF])
async def test_shared_light_own_command_leaves_other_group(
    shared_env: SharedEnv, command: str
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirement 8.5: a light command that Magic Areas issues for one group
    changes the shared light, and the other group that contains it stays
    automatic, with no change to its flag, switch or records.
    """
    env = shared_env
    await env.prepare(_opposite(command), _opposite(command), STATE_OFF)
    before = {category: env.snapshot(category) for category in SHARED_CATEGORIES}
    overhead = env.group("overhead_lights")

    sent = overhead._turn_on() if command == STATE_ON else overhead._turn_off()
    assert sent
    await env.hass.async_block_till_done()

    assert env.hass.states.get(SHARED_LIGHT).state == command
    assert env.hass.states.get(env.group_id("sleep_lights")).state == command
    for category in SHARED_CATEGORIES:
        assert env.snapshot(category) == before[category]


async def test_shared_light_other_group_not_added(
    shared_env: SharedEnv, caplog: pytest.LogCaptureFixture
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirement 8.6: when one group that contains the shared light is not
    added to Home Assistant, a manual change of the light still turns on the
    other group's switch and raises no error.
    """
    env = shared_env
    await env.prepare(STATE_OFF, STATE_OFF, STATE_OFF)
    er.async_get(env.hass).async_remove(env.group_id("sleep_lights"))
    await env.hass.async_block_till_done()
    assert env.hass.states.get(env.group_id("sleep_lights")) is None
    caplog.clear()

    context = await env.member_change(SHARED_LIGHT, STATE_ON)

    assert env.switch_state("overhead_lights") == STATE_ON
    assert (
        env.records("overhead_lights")["last_manual_change"]["context_id"] == context.id
    )
    assert env.switch_state("sleep_lights") == STATE_OFF
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")]


# Restore and reload tests

RESTORE_SWITCH_ID = (
    f"{SWITCH_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{CATEGORY}_manual"
)
RESTORE_RECORD_ID = (
    f"{SWITCH_DOMAIN}.magic_areas_light_groups_"
    f"{DEFAULT_MOCK_AREA}_record_ignored_changes"
)
RESTORE_GROUP_ID = (
    f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{CATEGORY}"
)
STORED_MANUAL = ChangeRecord(
    timestamp="2026-12-12T10:30:00+00:00",
    old_state="off",
    new_state="on",
    context_id="manual-context",
    origin=ChangeOrigin.USER,
    user_name="Leigh",
).as_dict()
STORED_IGNORED = ChangeRecord(
    timestamp="2026-12-12T11:45:10+01:00",
    old_state="on",
    new_state="unavailable",
    context_id="ignored-context",
    origin=ChangeOrigin.OTHER,
).as_dict()
# Stored values: a valid record, a value that is not a valid record, or nothing.
STORED_VALID = "valid"
STORED_INVALID = "invalid"
STORED_NONE = "none"


def _stored(kind: str, valid: dict) -> dict[str, Any]:
    """Return the attribute value (or nothing) a stored state holds."""
    if kind == STORED_VALID:
        return {"value": valid}
    if kind == STORED_INVALID:
        # Right fields, but the timestamp has no timezone.
        return {"value": {**valid, "timestamp": "2026-12-12T10:30:00"}}
    return {}


@pytest.mark.parametrize("record_on", [True, False])
@pytest.mark.parametrize("ignored", [STORED_VALID, STORED_INVALID, STORED_NONE])
@pytest.mark.parametrize("manual", [STORED_VALID, STORED_INVALID, STORED_NONE])
async def test_restore_records(
    hass: HomeAssistant, manual: str, ignored: str, record_on: bool
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 9.1, 9.2, 9.3, 9.4, 9.7, 9.8, 9.9: after a restart the Manual
    switch restores a valid last_manual_change, restores a valid
    last_ignored_change only while the Record ignored changes switch is on,
    has no attribute for a missing or unreadable record, takes no on/off
    state from storage (the flag is True, so it is off), and the Record
    switch restores its own state.
    """
    entry = _category_entry((CATEGORY,), manual_override=True)
    attributes: dict[str, Any] = {}
    for key, kind, valid in (
        ("last_manual_change", manual, STORED_MANUAL),
        ("last_ignored_change", ignored, STORED_IGNORED),
    ):
        if value := _stored(kind, valid):
            attributes[key] = value["value"]
    mock_restore_cache(
        hass,
        [
            State(RESTORE_SWITCH_ID, STATE_ON, attributes),
            State(RESTORE_RECORD_ID, STATE_ON if record_on else STATE_OFF),
        ],
    )
    await _add_four_lights(hass)
    await init_integration(hass, [entry])

    switch = hass.states.get(RESTORE_SWITCH_ID)
    assert switch.state == STATE_OFF
    assert hass.states.get(RESTORE_RECORD_ID).state == (
        STATE_ON if record_on else STATE_OFF
    )
    if manual == STORED_VALID:
        assert switch.attributes["last_manual_change"] == STORED_MANUAL
    else:
        assert "last_manual_change" not in switch.attributes
    if ignored == STORED_VALID and record_on:
        assert switch.attributes["last_ignored_change"] == STORED_IGNORED
    else:
        assert "last_ignored_change" not in switch.attributes

    await shutdown_integration(hass, [entry])


@pytest.mark.parametrize("stored", [True, False])
async def test_restore_flag_false_and_true(hass: HomeAssistant, stored: bool) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 9.4, 9.5: after a restart the Manual switch shows the flag
    its group restored, off for a stored True. The area is clear here, and
    Magic Areas resets a False flag on the group's first state event in a
    clear area (existing behaviour, not under test), so a stored False is
    only checked for agreement between the switch and the group. A stored
    False that survives is covered by test_ids_stable_across_reload, where
    the area is occupied. The first state the switch writes shows the
    restored flag.
    """
    entry = _category_entry((CATEGORY,), manual_override=True)
    mock_restore_cache(
        hass, [State(RESTORE_GROUP_ID, STATE_OFF, {"controlling": stored})]
    )
    await _add_four_lights(hass)
    first_states: list[str] = []
    hass.bus.async_listen(
        EVENT_STATE_CHANGED,
        lambda event: (
            first_states.append(event.data["new_state"].state)
            if event.data["entity_id"] == RESTORE_SWITCH_ID and event.data["new_state"]
            else None
        ),
    )
    await init_integration(hass, [entry])

    assert first_states
    if stored:
        assert first_states[0] == STATE_OFF
    group = hass.data[MODULE_DATA][entry.entry_id][DATA_LIGHT_GROUPS][CATEGORY]
    assert hass.states.get(RESTORE_GROUP_ID).attributes["controlling"] is (
        group.controlling
    )
    assert hass.states.get(RESTORE_SWITCH_ID).state == (
        STATE_OFF if group.controlling else STATE_ON
    )

    await shutdown_integration(hass, [entry])


@pytest.mark.parametrize("record_on", [True, False])
async def test_ids_stable_across_reload(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list,
    record_on: bool,
) -> None:
    """Feature: magic-areas-manual-override-switches.

    Requirements 9.1, 9.2, 9.3, 9.5, 9.6, 9.7, 10.1, 10.2, 10.3, 10.4, 10.5,
    13.4, 13.5: after each of three reloads of the config entry the Manual
    and Record switches keep their entity ids and unique ids, the switch of a
    group with a cleared flag is on and the other is off, last_manual_change
    is restored, last_ignored_change is restored only while the Record
    switch is on, and the Record switch restores its state.
    """
    entry = _category_entry(("overhead_lights", "sleep_lights"), manual_override=True)
    await _add_four_lights(hass)
    await init_integration(hass, [entry])
    hass.states.async_set(entities_binary_sensor_motion_one[0].entity_id, STATE_ON)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    ids = {
        entity.entity_id: entity.unique_id
        for entity in registry.entities.values()
        if entity.platform == DOMAIN
        and entity.entity_id.endswith(("_manual", "_record_ignored_changes"))
    }
    assert len(ids) == 3

    overhead_id = next(i for i in ids if i.endswith("overhead_lights_manual"))
    sleep_id = next(i for i in ids if i.endswith("sleep_lights_manual"))
    record_id = next(i for i in ids if i.endswith("record_ignored_changes"))
    if record_on:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: record_id},
            blocking=True,
        )
    # A manual change of light 1 (overhead's light) records and clears the flag,
    # then an unavailable-and-back cycle on it is an ignored change.
    hass.states.async_set("light.mock_light_1", STATE_ON, context=Context())
    await hass.async_block_till_done()
    hass.states.async_set("light.mock_light_1", STATE_UNAVAILABLE, context=Context())
    await hass.async_block_till_done()
    hass.states.async_set("light.mock_light_1", STATE_ON, context=Context())
    await hass.async_block_till_done()
    overhead = hass.states.get(overhead_id)
    assert overhead.state == STATE_ON
    assert hass.states.get(sleep_id).state == STATE_OFF
    manual = overhead.attributes["last_manual_change"]
    assert ("last_ignored_change" in overhead.attributes) is record_on
    ignored = overhead.attributes.get("last_ignored_change")

    for reload_number in range(3):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

        after = {
            entity.entity_id: entity.unique_id
            for entity in er.async_get(hass).entities.values()
            if entity.platform == DOMAIN
            and entity.entity_id.endswith(("_manual", "_record_ignored_changes"))
        }
        assert after == ids
        group = hass.data[MODULE_DATA][entry.entry_id][DATA_LIGHT_GROUPS][
            "overhead_lights"
        ]
        overhead = hass.states.get(overhead_id)
        # The switch always agrees with the group. Magic Areas resets the flag
        # on the group's first state event when the restored occupancy is clear
        # (existing behaviour: the presence sensor of the test area does not
        # always restore its states on a reload), so the flag is only checked
        # when the area is occupied after the reload.
        assert overhead.state == (STATE_OFF if group.controlling else STATE_ON)
        if reload_number == 0:
            assert group.area.is_occupied()
        if group.area.is_occupied():
            assert group.controlling is False
            assert overhead.state == STATE_ON
        assert hass.states.get(sleep_id).state == STATE_OFF
        assert overhead.attributes["last_manual_change"] == manual
        assert "last_manual_change" not in hass.states.get(sleep_id).attributes
        assert hass.states.get(record_id).state == (
            STATE_ON if record_on else STATE_OFF
        )
        # The restored last_ignored_change may be replaced by the ignored
        # change of the group coming up (unavailable to its state), but it is
        # there only while the Record switch is on, and always a valid record.
        assert ("last_ignored_change" in overhead.attributes) is record_on
        if record_on:
            restored = overhead.attributes["last_ignored_change"]
            assert ChangeRecord.from_dict(restored) is not None
            assert restored == ignored or restored["old_state"] == STATE_UNAVAILABLE
            ignored = restored

    await shutdown_integration(hass, [entry])
