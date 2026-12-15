"""Tests for the light group Manual override switches."""
import itertools
import random
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import EVENT_STATE_CHANGED, STATE_OFF, STATE_ON
from homeassistant.core import Context, Event, HomeAssistant
from custom_components.magic_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    DOMAIN,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    AreaStates,
)
from custom_components.magic_areas.const import ChangeKind, ChangeOrigin
from custom_components.magic_areas.light import GroupChange
from custom_components.magic_areas.switch.manual import (
    RECORD_STRING_FIELDS,
    ChangeRecord,
    build_record,
)
from homeassistant.util import dt as dt_util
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
    [pytest.param(value, id=f"non-dict-{value!r}") for value in
     (None, "text", 5, 1.5, True, [], [GOOD], ("a",), set())]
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
        key = rng.choice(("timestamp", "old_state", "new_state", "context_id", "origin"))
        if rng.random() < 0.4:
            del data[key]
        else:
            data[key] = rng.choice(
                [j for j in junk if not (isinstance(j, str) and key in RECORD_STRING_FIELDS
                 and key not in ("timestamp", "origin"))]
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
