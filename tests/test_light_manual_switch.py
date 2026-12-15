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
from custom_components.magic_areas.switch.manual import build_record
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
