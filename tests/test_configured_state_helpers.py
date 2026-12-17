"""Tests for the configured-state helpers and MagicArea.has_configured_state."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.magic_areas.base.magic import MagicArea
from custom_components.magic_areas.const import (
    CONF_ACCENT_ENTITY,
    CONF_DARK_ENTITY,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
    CONFIGURABLE_AREA_STATE_MAP,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
    AreaStates,
)
from custom_components.magic_areas.util import (
    configured_state_entity,
    is_state_configured,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)

MAPPED = [
    (AreaStates.SLEEP, CONF_SLEEP_ENTITY),
    (AreaStates.DARK, CONF_DARK_ENTITY),
    (AreaStates.ACCENT, CONF_ACCENT_ENTITY),
]


def test_old_unpacking_raised_value_error() -> None:
    """Document the bug: the map holds a key string, not a pair.

    The old implementation did ``state_entity, state_value = state_opts``, which
    raises ValueError for every mapped state.
    """
    for state, key in MAPPED:
        assert CONFIGURABLE_AREA_STATE_MAP[state] == key
        with pytest.raises(ValueError):
            _entity, _value = CONFIGURABLE_AREA_STATE_MAP[state]


@pytest.mark.parametrize(("state", "key"), MAPPED)
def test_entity_set(state: str, key: str) -> None:
    """An entity set for the state is configured and returned."""
    states = {key: "binary_sensor.thing"}
    assert is_state_configured(states, state) is True
    assert configured_state_entity(states, state) == "binary_sensor.thing"


@pytest.mark.parametrize(("state", "key"), MAPPED)
@pytest.mark.parametrize("states", [{"KEY": ""}, {"KEY": None}, {}, None])
def test_entity_not_set(state: str, key: str, states) -> None:
    """Empty, None, missing key and missing secondary_states are not configured."""
    if states:
        states = {key: next(iter(states.values()))}
    assert is_state_configured(states, state) is False
    assert configured_state_entity(states, state) is None


def test_unmapped_state() -> None:
    """A state with no entity setting is never configured."""
    states = {CONF_SLEEP_ENTITY: "binary_sensor.x"}
    assert is_state_configured(states, AreaStates.OCCUPIED) is False
    assert configured_state_entity(states, AreaStates.OCCUPIED) is None


@pytest.mark.parametrize("with_entities", [True, False])
async def test_magic_area_methods(hass: HomeAssistant, with_entities: bool) -> None:
    """The MagicArea methods follow the area's config."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    if with_entities:
        data[CONF_SECONDARY_STATES] = {
            CONF_SLEEP_ENTITY: "binary_sensor.sleep",
            CONF_DARK_ENTITY: "",
            CONF_ACCENT_ENTITY: "binary_sensor.accent",
        }
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    await init_integration(hass, [entry])
    try:
        area: MagicArea = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
        if with_entities:
            assert area.has_configured_state(AreaStates.SLEEP) is True
            assert area.configured_state_entity(AreaStates.SLEEP) == (
                "binary_sensor.sleep"
            )
            assert area.has_configured_state(AreaStates.ACCENT) is True
            assert area.has_configured_state(AreaStates.DARK) is False
            assert area.configured_state_entity(AreaStates.DARK) is None
        else:
            for state, _key in MAPPED:
                assert area.has_configured_state(state) is False
                assert area.configured_state_entity(state) is None
        assert area.has_configured_state(AreaStates.OCCUPIED) is False
    finally:
        await shutdown_integration(hass, [entry])
