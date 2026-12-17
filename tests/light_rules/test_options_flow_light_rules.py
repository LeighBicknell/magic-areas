"""Tests for the light rules step of the options flow."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.magic_areas.const import (
    CONF_ACCENT_ENTITY,
    CONF_DARK_ENTITY,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_LIGHT_RULES,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
    DOMAIN,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_RULES_KEY_ARRIVE_OR_CLEAR,
    LIGHT_RULES_KEY_CATEGORIES,
    LIGHT_RULES_KEY_CHOICES,
    LIGHT_RULES_KEY_UNCATEGORISED,
)
from custom_components.magic_areas.light_control import form as form_module
from custom_components.magic_areas.light_control.issues import (
    async_create_state_only_issue,
    issue_id,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockLight

SLEEP = "binary_sensor.sleep"
ACCENT = "binary_sensor.accent"
DARK = "binary_sensor.dark"

OLD_FEATURE_KEYS = {
    CONF_OVERHEAD_LIGHTS: ["light.mock_light_1"],
    CONF_OVERHEAD_LIGHTS_STATES: ["occupied"],
    CONF_OVERHEAD_LIGHTS_ACT_ON: ["occupancy"],
}

EN_JSON = Path(form_module.__file__).parents[1] / "translations" / "en.json"


def _entry(secondary_states: dict | None = None) -> MockConfigEntry:
    """Create an entry with light groups enabled and mirrored options."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {CONF_FEATURE_LIGHT_GROUPS: dict(OLD_FEATURE_KEYS)}
    if secondary_states is not None:
        data[CONF_SECONDARY_STATES] = secondary_states
    # The options flow reads the saved options, so mirror the data there.
    return MockConfigEntry(domain=DOMAIN, data=data, options=dict(data))


@pytest.fixture(name="_lights")
async def setup_lights(hass: HomeAssistant) -> list[MockLight]:
    """Create two mock lights in the default area."""
    lights = [
        MockLight(name="mock_light_1", state="off", unique_id="unique_light_1"),
        MockLight(name="mock_light_2", state="off", unique_id="unique_light_2"),
    ]
    await setup_mock_entities(hass, LIGHT_DOMAIN, {DEFAULT_MOCK_AREA: lights})
    return lights


async def _open_step(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    """Open the light groups step and return the form result."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "feature_conf_light_groups"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "feature_conf_light_groups"
    return result


def _section_fields(result: dict, category: str) -> set[str]:
    schema = result["data_schema"].schema
    key = next(k for k in schema if str(k) == category)
    return {str(k) for k in schema[key].schema.schema}


async def test_sections_are_shown(hass: HomeAssistant, _lights) -> None:
    """Requirements 10.1, 11.3: one section per category with a summary."""
    entry = _entry()
    await init_integration(hass, [entry])
    try:
        result = await _open_step(hass, entry)
        schema = result["data_schema"].schema
        assert {str(k) for k in schema} == {
            *LIGHT_GROUP_CATEGORIES,
            LIGHT_RULES_KEY_UNCATEGORISED,
        }
        placeholders = result["description_placeholders"]
        for category in LIGHT_GROUP_CATEGORIES:
            assert f"{category}_summary" in placeholders
        assert placeholders["overhead_lights_summary"].startswith("1 light")
        assert placeholders["task_lights_summary"] == "no lights"
        # mock_light_2 is in no category.
        help_text = placeholders["uncategorised_help"]
        assert help_text.startswith(form_module.UNCATEGORISED_LIST_INTRO)
        assert "- mock_light_2" in help_text
        assert "is a group of" not in help_text
    finally:
        await shutdown_integration(hass, [entry])


@pytest.mark.parametrize(
    ("group_state", "members", "is_group"),
    [
        ("on", ["light.mock_light_1", "light.ghost"], True),
        ("unavailable", ["light.mock_light_1"], False),
        ("on", [], False),
        ("on", "light.mock_light_1", False),
    ],
)
async def test_group_membership_is_resolved(
    hass: HomeAssistant,
    _lights,
    group_state: str,
    members: object,
    is_group: bool,
) -> None:
    """Requirements 11.3, 11.4: a light group lists its member names."""
    entry = _entry()
    await init_integration(hass, [entry])
    try:
        hass.states.async_set(
            "light.mock_light_2",
            group_state,
            {"friendly_name": "mock_light_2", "entity_id": members},
        )
        result = await _open_step(hass, entry)
        help_text = result["description_placeholders"]["uncategorised_help"]
        assert "mock_light_2" in help_text
        if is_group:
            # Unknown member falls back to its entity id.
            assert "mock_light_2 is a group of mock_light_1, light.ghost" in help_text
        else:
            assert "is a group of" not in help_text
        # The list of uncategorised lights does not change.
        assert "mock_light_1 is a group" not in help_text
    finally:
        await shutdown_integration(hass, [entry])


@pytest.mark.parametrize(
    ("secondary_states", "expected"),
    [
        (None, {"choice_normal"}),
        ({CONF_SLEEP_ENTITY: SLEEP}, {"choice_normal", "choice_sleep"}),
        ({CONF_ACCENT_ENTITY: ACCENT}, {"choice_normal", "choice_accent"}),
        (
            {CONF_SLEEP_ENTITY: SLEEP, CONF_ACCENT_ENTITY: ACCENT},
            {"choice_normal", "choice_sleep", "choice_accent", "choice_both"},
        ),
    ],
)
async def test_dropdowns_follow_configured_entities(
    hass: HomeAssistant,
    _lights,
    secondary_states: dict | None,
    expected: set[str],
) -> None:
    """Requirements 10.4 to 10.7: Sleep, Accent and combined dropdowns are hidden."""
    entry = _entry(secondary_states)
    await init_integration(hass, [entry])
    try:
        result = await _open_step(hass, entry)
        for category in LIGHT_GROUP_CATEGORIES:
            fields = _section_fields(result, category)
            assert {f for f in fields if f.startswith("choice_")} == expected
            assert "dark_only" not in fields
    finally:
        await shutdown_integration(hass, [entry])


@pytest.mark.parametrize(
    ("secondary_states", "expected"),
    [
        (None, form_module.SITUATION_HINT_NEITHER),
        ({CONF_SLEEP_ENTITY: SLEEP}, form_module.SITUATION_HINT_NO_ACCENT),
        ({CONF_ACCENT_ENTITY: ACCENT}, form_module.SITUATION_HINT_NO_SLEEP),
        ({CONF_SLEEP_ENTITY: SLEEP, CONF_ACCENT_ENTITY: ACCENT}, ""),
    ],
)
async def test_situation_hint_placeholder(
    hass: HomeAssistant,
    _lights,
    secondary_states: dict | None,
    expected: str,
) -> None:
    """Requirement 10.15: the step passes the situation hint placeholder."""
    entry = _entry(secondary_states)
    await init_integration(hass, [entry])
    try:
        result = await _open_step(hass, entry)
        hint = result["description_placeholders"]["situation_hint"]
        if expected:
            assert hint == form_module.SITUATION_HINT_SEPARATOR + expected
        else:
            assert hint == ""
    finally:
        await shutdown_integration(hass, [entry])


async def test_dark_option_needs_dark_entity(hass: HomeAssistant, _lights) -> None:
    """Requirement 10.10: the dark option only shows with a Dark entity."""
    entry = _entry({CONF_DARK_ENTITY: DARK})
    await init_integration(hass, [entry])
    try:
        result = await _open_step(hass, entry)
        assert "dark_only" in _section_fields(result, "overhead_lights")
    finally:
        await shutdown_integration(hass, [entry])


async def test_submit_saves_rules_and_keeps_old_keys(
    hass: HomeAssistant, _lights
) -> None:
    """Requirements 10.2, 12.1: submit saves light_rules, old keys stay."""
    entry = _entry()
    await init_integration(hass, [entry])
    try:
        result = await _open_step(hass, entry)
        user_input = {
            "overhead_lights": {
                "lights": ["light.mock_light_1", "light.mock_light_2"],
                "choice_normal": "always",
                LIGHT_RULES_KEY_ARRIVE_OR_CLEAR: True,
            },
            "sleep_lights": {},
            "accent_lights": {},
            "task_lights": {},
            LIGHT_RULES_KEY_UNCATEGORISED: False,
        }
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input
        )
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "finish"}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        saved = result["data"][CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS]
        assert saved[CONF_OVERHEAD_LIGHTS] == [
            "light.mock_light_1",
            "light.mock_light_2",
        ]
        assert saved[CONF_OVERHEAD_LIGHTS_STATES] == ["occupied"]
        assert saved[CONF_OVERHEAD_LIGHTS_ACT_ON] == ["occupancy"]
        rules = saved[CONF_LIGHT_RULES]
        overhead = rules[LIGHT_RULES_KEY_CATEGORIES]["overhead_lights"]
        assert overhead[LIGHT_RULES_KEY_CHOICES]["normal"] == "always"
        assert overhead[LIGHT_RULES_KEY_ARRIVE_OR_CLEAR] is True
        assert rules[LIGHT_RULES_KEY_UNCATEGORISED] is False
        await hass.async_block_till_done()
    finally:
        await shutdown_integration(hass, [entry])


async def test_submit_deletes_repairs_issue(hass: HomeAssistant, _lights) -> None:
    """Requirement 9.3: saving the form clears the area's Repairs notices."""
    entry = _entry()
    await init_integration(hass, [entry])
    try:
        async_create_state_only_issue(hass, entry, "Mock", "overhead_lights")
        registry = ir.async_get(hass)
        assert registry.async_get_issue(
            DOMAIN, issue_id(entry.entry_id, "overhead_lights")
        )
        result = await _open_step(hass, entry)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {category: {} for category in LIGHT_GROUP_CATEGORIES},
        )
        assert result["type"] is FlowResultType.MENU
        assert (
            registry.async_get_issue(
                DOMAIN, issue_id(entry.entry_id, "overhead_lights")
            )
            is None
        )
    finally:
        await shutdown_integration(hass, [entry])


def test_en_json_has_every_form_key_and_no_removed_labels() -> None:
    """Requirements 12.2, 12.3: all form keys are translated, old labels are gone."""
    en = json.loads(EN_JSON.read_text(encoding="utf-8"))
    step = en["options"]["step"]["feature_conf_light_groups"]

    ctx = form_module.FormContext(
        has_sleep_entity=True,
        has_accent_entity=True,
        has_dark_entity=True,
        extended_time=5,
        area_lights=(),
        uncategorised_lights=(),
    )
    schema = form_module.build_schema(ctx, {}, True).schema
    for key in schema:
        name = str(key)
        if name in LIGHT_GROUP_CATEGORIES:
            section = step["sections"][name]
            assert section["name"]
            assert f"{{{name}_summary}}" in section["description"]
            for field in schema[key].schema.schema:
                assert str(field) in section["data"], (name, str(field))
            assert {"lights", "dark_only", "arrive_or_clear"} <= set(
                section["data_description"]
            )
        else:
            assert name in step["data"]
    assert (
        "{uncategorised_help}"
        in step["data_description"][LIGHT_RULES_KEY_UNCATEGORISED]
    )

    # The Extended label is built at runtime so it can show the real number.
    options = en["selector"]["light_rules_choice"]["options"]
    assert set(options) == {"off", "occupied", "always"}
    assert options["off"] == form_module.CHOICE_LABELS[form_module.Choice.OFF]

    text = json.dumps([step, en["selector"]["light_rules_choice"]])
    for removed in (
        "Nobody there",
        "Just arrived",
        "Been there a while",
        "act on",
        "_states",
        "_act_on",
        "precedence",
    ):
        assert removed not in text, removed
