"""Tests for the light group Manual override switches."""
from collections.abc import AsyncGenerator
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
