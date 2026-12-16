"""Tests for the opt-in manual_override feature toggle."""

import json
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.magic_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_FEATURE_MANUAL_OVERRIDE,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS_STATES,
    DOMAIN,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    AreaStates,
)
from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockLight

EN_JSON = (
    Path(__file__).parent.parent
    / "custom_components"
    / "magic_areas"
    / "translations"
    / "en.json"
)

LIGHT_GROUPS = {
    CONF_OVERHEAD_LIGHTS: ["light.mock_light_1"],
    CONF_OVERHEAD_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
    CONF_OVERHEAD_LIGHTS_STATES: [AreaStates.OCCUPIED],
    CONF_TASK_LIGHTS: ["light.mock_light_2"],
    CONF_TASK_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
    CONF_TASK_LIGHTS_STATES: [AreaStates.OCCUPIED],
}
EXPECTED_SWITCHES = {
    f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_overhead_lights_manual",
    f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_task_lights_manual",
    f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_record_ignored_changes",
}


def _entry(features: dict, area: MockAreaIds = DEFAULT_MOCK_AREA) -> MockConfigEntry:
    """Create a config entry with the given enabled features."""
    data = get_basic_config_entry_data(area)
    data[CONF_ENABLED_FEATURES] = features
    return MockConfigEntry(domain=DOMAIN, data=data)


def _manual_entries(hass: HomeAssistant) -> dict[str, str]:
    """Return {entity_id: unique_id} of the manual override registry entries."""
    registry = er.async_get(hass)
    return {
        entry.entity_id: entry.unique_id
        for entry in registry.entities.values()
        if entry.domain == SWITCH_DOMAIN
        and (
            entry.entity_id.endswith("_manual")
            or entry.entity_id.endswith("_record_ignored_changes")
        )
    }


async def _set_features(
    hass: HomeAssistant, entry: MockConfigEntry, features: dict
) -> None:
    """Save the enabled features through the options flow, which reloads the entry."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "select_features"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {feature: enabled for feature, enabled in features.items()},
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


@pytest.fixture(name="_lights")
async def setup_lights(hass: HomeAssistant) -> list[MockLight]:
    """Create two mock lights in the default area."""
    lights = [
        MockLight(name="mock_light_1", state="off", unique_id="unique_light_1"),
        MockLight(name="mock_light_2", state="off", unique_id="unique_light_2"),
    ]
    await setup_mock_entities(hass, LIGHT_DOMAIN, {DEFAULT_MOCK_AREA: lights})
    return lights


async def test_enabled_creates_switches(hass: HomeAssistant, _lights) -> None:
    """Requirements 12.9, 12.10: enabled feature creates the switches."""
    entry = _entry(
        {CONF_FEATURE_LIGHT_GROUPS: LIGHT_GROUPS, CONF_FEATURE_MANUAL_OVERRIDE: {}}
    )
    await init_integration(hass, [entry])

    assert set(_manual_entries(hass)) == EXPECTED_SWITCHES
    for entity_id in EXPECTED_SWITCHES:
        assert hass.states.get(entity_id) is not None

    await shutdown_integration(hass, [entry])


async def test_disabled_and_never_enabled_create_nothing(
    hass: HomeAssistant, _lights
) -> None:
    """Requirements 1.11, 6.12, 11.10, 12.8, 13.10: no switches without the feature.

    Old option data without the key still validates and loads.
    """
    entry = _entry({CONF_FEATURE_LIGHT_GROUPS: LIGHT_GROUPS})
    await init_integration(hass, [entry])

    assert not _manual_entries(hass)
    assert hass.states.get(next(iter(EXPECTED_SWITCHES))) is None
    # The Light Control switch is still created as before.
    assert hass.states.get(
        f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_light_control"
    )

    await shutdown_integration(hass, [entry])


async def test_toggle_removes_and_restores_same_ids(
    hass: HomeAssistant, _lights
) -> None:
    """Requirements 6.13, 12.10, 12.11, 12.12, 13.10: enable, disable, enable.

    Saving the options reloads the entry; disabling removes every entry and
    enabling again recreates the same entity ids and unique ids.
    """
    entry = _entry({CONF_FEATURE_LIGHT_GROUPS: LIGHT_GROUPS})
    # The options flow starts from the stored options, as after a first save.
    entry = MockConfigEntry(domain=DOMAIN, data=entry.data, options=dict(entry.data))
    await init_integration(hass, [entry])
    assert not _manual_entries(hass)

    await _set_features(
        hass, entry, {CONF_FEATURE_LIGHT_GROUPS: True, CONF_FEATURE_MANUAL_OVERRIDE: True}
    )
    enabled = _manual_entries(hass)
    assert set(enabled) == EXPECTED_SWITCHES

    await _set_features(
        hass,
        entry,
        {CONF_FEATURE_LIGHT_GROUPS: True, CONF_FEATURE_MANUAL_OVERRIDE: False},
    )
    assert not _manual_entries(hass)
    for entity_id in EXPECTED_SWITCHES:
        assert hass.states.get(entity_id) is None

    await _set_features(
        hass, entry, {CONF_FEATURE_LIGHT_GROUPS: True, CONF_FEATURE_MANUAL_OVERRIDE: True}
    )
    assert _manual_entries(hass) == enabled

    await shutdown_integration(hass, [entry])


async def test_enabled_without_light_groups_is_inert(hass: HomeAssistant) -> None:
    """Requirements 12.13, 12.5: feature on, no light groups: no switches, no error."""
    entry = _entry({CONF_FEATURE_MANUAL_OVERRIDE: {}})
    await init_integration(hass, [entry])

    assert not _manual_entries(hass)

    await shutdown_integration(hass, [entry])


async def test_enabled_without_categories_is_inert(hass: HomeAssistant) -> None:
    """Requirements 12.3, 12.13: light groups on but no category group."""
    entry = _entry({CONF_FEATURE_LIGHT_GROUPS: {}, CONF_FEATURE_MANUAL_OVERRIDE: {}})
    await init_integration(hass, [entry])

    assert not _manual_entries(hass)

    await shutdown_integration(hass, [entry])


async def test_feature_selection_form(hass: HomeAssistant, _lights) -> None:
    """Requirements 11.6, 11.7, 12.6, 12.7, 12.14: selection entry, default off.

    The feature is listed in the Feature selection step, is off when never
    stored, and has no entry in the options menu.
    """
    entry = _entry({CONF_FEATURE_LIGHT_GROUPS: LIGHT_GROUPS})
    await init_integration(hass, [entry])

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert not any("manual_override" in option for option in result["menu_options"])

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "select_features"}
    )
    assert result["type"] is FlowResultType.FORM
    keys = {str(key): key for key in result["data_schema"].schema}
    assert CONF_FEATURE_MANUAL_OVERRIDE in keys
    assert keys[CONF_FEATURE_MANUAL_OVERRIDE].default() is False

    # Enabling it adds no menu entry either.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_FEATURE_LIGHT_GROUPS: True, CONF_FEATURE_MANUAL_OVERRIDE: True},
    )
    assert result["type"] is FlowResultType.MENU
    assert not any("manual_override" in option for option in result["menu_options"])

    await shutdown_integration(hass, [entry])


async def test_feature_selection_form_meta_area(hass: HomeAssistant) -> None:
    """Requirement 12.15: the feature is not listed for a meta area."""
    entry = _entry({}, area=MockAreaIds.INTERIOR)
    await init_integration(hass, [entry], areas=[MockAreaIds.INTERIOR])

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "select_features"}
    )
    assert result["type"] is FlowResultType.FORM
    assert CONF_FEATURE_MANUAL_OVERRIDE not in {
        str(key) for key in result["data_schema"].schema
    }

    await shutdown_integration(hass, [entry])


def test_feature_label_in_en_json() -> None:
    """Requirement 12.6: the Feature selection label exists in en.json."""
    translations = json.loads(EN_JSON.read_text(encoding="utf-8"))
    data = translations["options"]["step"]["select_features"]["data"]
    assert data[CONF_FEATURE_MANUAL_OVERRIDE] == "Create manual override switches"


def _light_groups(*categories: str) -> dict:
    """Return the light groups feature options for the given categories."""
    return {
        key: value
        for key, value in LIGHT_GROUPS.items()
        if any(key.startswith(category) for category in categories)
    }


async def _set_options(
    hass: HomeAssistant, entry: MockConfigEntry, features: dict
) -> None:
    """Replace the enabled features in the entry options and reload the entry."""
    options = dict(entry.options)
    options[CONF_ENABLED_FEATURES] = features
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def _switch_ids(*names: str) -> set[str]:
    """Return the entity ids of the given manual switch names."""
    return {f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{n}" for n in names}


async def test_cleanup_on_category_change(hass: HomeAssistant, _lights) -> None:
    """Requirements 10.8, 10.9, 12.4, 10.1, 10.4, 13.5: stale entries are removed.

    Removing a category removes that Manual switch only, removing the last
    category removes the Manual switch and the Record ignored changes switch,
    and adding a category back recreates its switch with the same ids.
    """
    both = {
        CONF_FEATURE_LIGHT_GROUPS: _light_groups("overhead_lights", "task_lights"),
        CONF_FEATURE_MANUAL_OVERRIDE: {},
    }
    entry = _entry(both)
    entry = MockConfigEntry(domain=DOMAIN, data=entry.data, options=dict(entry.data))
    await init_integration(hass, [entry])
    full = _manual_entries(hass)
    assert set(full) == EXPECTED_SWITCHES

    await _set_options(
        hass,
        entry,
        {
            CONF_FEATURE_LIGHT_GROUPS: _light_groups("overhead_lights"),
            CONF_FEATURE_MANUAL_OVERRIDE: {},
        },
    )
    assert set(_manual_entries(hass)) == _switch_ids(
        "overhead_lights_manual", "record_ignored_changes"
    )
    assert hass.states.get(next(i for i in EXPECTED_SWITCHES if "task" in i)) is None

    await _set_options(
        hass,
        entry,
        {CONF_FEATURE_LIGHT_GROUPS: {}, CONF_FEATURE_MANUAL_OVERRIDE: {}},
    )
    assert not _manual_entries(hass)
    for entity_id in EXPECTED_SWITCHES:
        assert hass.states.get(entity_id) is None

    await _set_options(hass, entry, both)
    assert _manual_entries(hass) == full

    await shutdown_integration(hass, [entry])


NO_SWITCH_CASES = {
    "meta_area": (
        MockAreaIds.INTERIOR,
        {CONF_FEATURE_LIGHT_GROUPS: LIGHT_GROUPS, CONF_FEATURE_MANUAL_OVERRIDE: {}},
    ),
    "light_groups_disabled": (
        DEFAULT_MOCK_AREA,
        {CONF_FEATURE_MANUAL_OVERRIDE: {}},
    ),
    "feature_disabled": (
        DEFAULT_MOCK_AREA,
        {CONF_FEATURE_LIGHT_GROUPS: LIGHT_GROUPS},
    ),
    "no_category": (
        DEFAULT_MOCK_AREA,
        {CONF_FEATURE_LIGHT_GROUPS: {}, CONF_FEATURE_MANUAL_OVERRIDE: {}},
    ),
}


@pytest.mark.parametrize("case", list(NO_SWITCH_CASES))
async def test_no_manual_switches_for_meta_or_disabled(
    hass: HomeAssistant, _lights, case: str
) -> None:
    """Requirements 12.1, 12.2, 12.3, 12.5, 12.8: no Manual or Record switches.

    A meta area, an area with light groups disabled, an area without the
    feature and an area without a category group get no Manual switch and no
    Record ignored changes switch, and the entry still loads. Where the area
    is not a meta area the Light Control switch is created as before.
    """
    area, features = NO_SWITCH_CASES[case]
    entry = _entry(features, area=area)
    await init_integration(hass, [entry], areas=[area])

    assert entry.state is ConfigEntryState.LOADED
    assert not _manual_entries(hass)
    light_control = (
        f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_light_control"
    )
    if case in ("feature_disabled", "no_category"):
        assert hass.states.get(light_control) is not None

    await shutdown_integration(hass, [entry])
