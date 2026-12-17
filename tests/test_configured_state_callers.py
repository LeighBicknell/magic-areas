"""Tests for the callers that read the configured secondary-state entities.

They cover the presence sensor's secondary-state lookups and the light groups
options step, which must keep the behaviour they had before they moved onto
the ``has_configured_state`` / ``configured_state_entity`` helpers.
"""

# pylint: disable=protected-access

from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.magic_areas.base.magic import MagicArea
from custom_components.magic_areas.binary_sensor.presence import AreaStateTrackerEntity
from custom_components.magic_areas.const import (
    CONF_ACCENT_ENTITY,
    CONF_DARK_ENTITY,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
    AreaStates,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)

SLEEP = "binary_sensor.sleep"
ACCENT = "binary_sensor.accent"


def _entry(secondary_states: dict | None, features: dict | None = None):
    """Create a config entry with the given secondary states."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    if secondary_states is not None:
        data[CONF_SECONDARY_STATES] = secondary_states
    if features is not None:
        data[CONF_ENABLED_FEATURES] = features
    # The options flow reads the saved options, so mirror the data there.
    return MockConfigEntry(domain=DOMAIN, data=data, options=dict(data))


@pytest.mark.parametrize(
    ("secondary_states", "expected"),
    [
        (None, []),
        ({CONF_SLEEP_ENTITY: "", CONF_DARK_ENTITY: None}, []),
        ({CONF_SLEEP_ENTITY: SLEEP}, [AreaStates.SLEEP]),
        (
            {CONF_SLEEP_ENTITY: SLEEP, CONF_ACCENT_ENTITY: ACCENT},
            [AreaStates.SLEEP, AreaStates.ACCENT],
        ),
    ],
)
async def test_presence_configured_secondary_states(
    hass: HomeAssistant, secondary_states: dict | None, expected: list[str]
) -> None:
    """The presence sensor lists the configured states in map order."""
    entry = _entry(secondary_states)
    await init_integration(hass, [entry])
    try:
        area: MagicArea = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
        sensor = SimpleNamespace(area=area)
        result = AreaStateTrackerEntity._get_configured_secondary_states(
            sensor
        )  # noqa: SLF001
        assert result == expected
    finally:
        await shutdown_integration(hass, [entry])


async def test_presence_secondary_states_from_entity_states(
    hass: HomeAssistant,
) -> None:
    """Secondary states are derived from the configured entities' states."""
    entry = _entry({CONF_SLEEP_ENTITY: SLEEP, CONF_ACCENT_ENTITY: ACCENT})
    await init_integration(hass, [entry])
    try:
        area: MagicArea = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
        hass.states.async_set(SLEEP, "on")
        hass.states.async_set(ACCENT, "off")
        sensor = SimpleNamespace(area=area, hass=hass)
        sensor._get_configured_secondary_states = (  # noqa: SLF001
            lambda: AreaStateTrackerEntity._get_configured_secondary_states(
                sensor
            )  # noqa: SLF001
        )
        sensor._valid_on_states = lambda extra: ["on", *extra]  # noqa: SLF001
        states = AreaStateTrackerEntity._get_secondary_states(sensor)  # noqa: SLF001
        assert AreaStates.SLEEP in states
        assert AreaStates.ACCENT not in states
        # Dark is assumed when no Dark entity is configured.
        assert AreaStates.DARK in states
    finally:
        await shutdown_integration(hass, [entry])


async def _light_groups_state_options(
    hass: HomeAssistant, entry: MockConfigEntry
) -> set[str]:
    """Open the light groups step and return the selectable states."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "feature_conf_light_groups"}
    )
    assert result["type"] is FlowResultType.FORM
    schema = result["data_schema"].schema
    section_key = next(k for k in schema if str(k) == "overhead_lights")
    fields = {str(k) for k in schema[section_key].schema.schema}
    # One dropdown per situation the area can be in ("choice_sleep" and so on).
    situation_to_state = {"sleep": AreaStates.SLEEP, "accent": AreaStates.ACCENT}
    return {
        situation_to_state[name.removeprefix("choice_")]
        for name in fields
        if name.removeprefix("choice_") in situation_to_state
    }


@pytest.mark.parametrize(
    ("secondary_states", "extra"),
    [
        (None, set()),
        ({CONF_SLEEP_ENTITY: "", CONF_DARK_ENTITY: "binary_sensor.dark"}, set()),
        ({CONF_SLEEP_ENTITY: SLEEP}, {AreaStates.SLEEP}),
        (
            {CONF_SLEEP_ENTITY: SLEEP, CONF_ACCENT_ENTITY: ACCENT},
            {AreaStates.SLEEP, AreaStates.ACCENT},
        ),
    ],
)
async def test_light_groups_step_offers_configured_states(
    hass: HomeAssistant, secondary_states: dict | None, extra: set[str]
) -> None:
    """The light groups step offers only states with a configured entity."""
    entry = _entry(secondary_states, {CONF_FEATURE_LIGHT_GROUPS: {}})
    await init_integration(hass, [entry])
    try:
        offered = await _light_groups_state_options(hass, entry)
        assert {AreaStates.SLEEP, AreaStates.ACCENT} & offered == extra
        assert AreaStates.DARK not in offered
    finally:
        await shutdown_integration(hass, [entry])
