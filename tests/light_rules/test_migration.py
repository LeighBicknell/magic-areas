"""Tests for the light rules migration and its wiring in async_migrate_entry."""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.const import ATTR_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.magic_areas import async_migrate_entry
from custom_components.magic_areas.const import (
    AREA_TYPE_INTERIOR,
    AREA_TYPE_META,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_LIGHT_RULES,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS_STATES,
    CONF_TYPE,
    DOMAIN,
    MagicConfigEntryVersion,
)
from custom_components.magic_areas.light_control.issues import issue_id


def _light_groups(**extra: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        CONF_OVERHEAD_LIGHTS: ["light.a"],
        CONF_OVERHEAD_LIGHTS_STATES: ["occupied"],
        CONF_OVERHEAD_LIGHTS_ACT_ON: ["occupancy", "state"],
        CONF_TASK_LIGHTS: ["light.b"],
        CONF_TASK_LIGHTS_STATES: ["occupied", "dark"],
        CONF_TASK_LIGHTS_ACT_ON: ["state"],
    }
    config.update(extra)
    return config


def _source(light_groups: dict[str, Any], area_type: str | None = None) -> dict:
    source: dict[str, Any] = {
        CONF_ENABLED_FEATURES: {CONF_FEATURE_LIGHT_GROUPS: light_groups}
    }
    if area_type:
        source[CONF_TYPE] = area_type
    return source


def _entry(
    hass: HomeAssistant,
    *,
    data: dict | None = None,
    options: dict | None = None,
    minor: int = 1,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kitchen",
        data={ATTR_NAME: "Kitchen", CONF_TYPE: AREA_TYPE_INTERIOR, **(data or {})},
        options=options or {},
        version=MagicConfigEntryVersion.MAJOR,
        minor_version=minor,
    )
    entry.add_to_hass(hass)
    return entry


def _groups(source: Any) -> dict[str, Any]:
    return source[CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS]


def _issues(hass: HomeAssistant, entry: MockConfigEntry) -> list[str]:
    registry = ir.async_get(hass)
    return [
        category
        for category in (
            "overhead_lights",
            "task_lights",
            "sleep_lights",
            "accent_lights",
        )
        if registry.async_get_issue(DOMAIN, issue_id(entry.entry_id, category))
    ]


async def test_options_converted_and_old_keys_kept(hass: HomeAssistant) -> None:
    """Options converted and old keys kept."""
    old = _light_groups()
    entry = _entry(hass, options=_source(copy.deepcopy(old)))

    assert await async_migrate_entry(hass, entry) is True

    assert entry.minor_version == 2
    assert entry.version == MagicConfigEntryVersion.MAJOR
    migrated = _groups(entry.options)
    assert CONF_LIGHT_RULES in migrated
    for key, value in old.items():
        assert migrated[key] == value


async def test_state_only_category_creates_one_issue(hass: HomeAssistant) -> None:
    """State only category creates one issue."""
    entry = _entry(hass, options=_source(_light_groups()))

    await async_migrate_entry(hass, entry)

    assert _issues(hass, entry) == ["task_lights"]
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, issue_id(entry.entry_id, "task_lights")
    )
    assert issue is not None
    assert issue.translation_placeholders == {
        "area": "Kitchen",
        "category": "task lights",
    }


async def test_second_migration_changes_nothing(hass: HomeAssistant) -> None:
    """Second migration changes nothing."""
    entry = _entry(hass, options=_source(_light_groups()))
    await async_migrate_entry(hass, entry)
    first = copy.deepcopy(dict(entry.options))
    first_data = copy.deepcopy(dict(entry.data))

    # Force the migration to run again, as after an upgrade, downgrade, upgrade.
    hass.config_entries.async_update_entry(entry, minor_version=1)
    await async_migrate_entry(hass, entry)

    assert dict(entry.options) == first
    assert dict(entry.data) == first_data
    assert entry.minor_version == 2
    assert _issues(hass, entry) == ["task_lights"]


async def test_options_preferred_over_data(hass: HomeAssistant) -> None:
    """Options preferred over data."""
    data_groups = _light_groups(**{CONF_OVERHEAD_LIGHTS: ["light.data"]})
    option_groups = _light_groups(**{CONF_OVERHEAD_LIGHTS: ["light.opt"]})
    entry = _entry(hass, data=_source(data_groups), options=_source(option_groups))

    await async_migrate_entry(hass, entry)

    assert CONF_LIGHT_RULES in _groups(entry.options)
    assert CONF_LIGHT_RULES not in _groups(entry.data)


async def test_data_used_when_options_have_no_light_groups(
    hass: HomeAssistant,
) -> None:
    """Data used when options have no light groups."""
    entry = _entry(
        hass,
        data=_source(_light_groups()),
        options={"reload_on_registry_change": True},
    )

    await async_migrate_entry(hass, entry)

    assert CONF_LIGHT_RULES in _groups(entry.data)
    assert entry.options == {"reload_on_registry_change": True}
    assert entry.minor_version == 2


async def test_meta_area_unchanged(hass: HomeAssistant) -> None:
    """Meta area unchanged."""
    source = _source(_light_groups(), AREA_TYPE_META)
    entry = _entry(hass, options=copy.deepcopy(source))

    await async_migrate_entry(hass, entry)

    assert dict(entry.options) == source
    assert _issues(hass, entry) == []
    assert entry.minor_version == 2


async def test_entry_without_light_groups_only_bumps_version(
    hass: HomeAssistant,
) -> None:
    """Entry without light groups only bumps version."""
    entry = _entry(hass, options={CONF_ENABLED_FEATURES: {}})

    assert await async_migrate_entry(hass, entry) is True

    assert dict(entry.options) == {CONF_ENABLED_FEATURES: {}}
    assert entry.minor_version == 2


async def test_conversion_error_leaves_data_and_sets_minor(
    hass: HomeAssistant,
) -> None:
    """Conversion error leaves data and sets minor."""
    source = _source(_light_groups())
    entry = _entry(hass, options=copy.deepcopy(source))

    with patch(
        "custom_components.magic_areas.light_control.migration.convert_feature_config",
        side_effect=RuntimeError("boom"),
    ):
        assert await async_migrate_entry(hass, entry) is True

    assert dict(entry.options) == source
    assert _issues(hass, entry) == []
    assert entry.minor_version == 2


async def test_already_migrated_entry_is_not_converted(hass: HomeAssistant) -> None:
    """Already migrated entry is not converted."""
    source = _source(_light_groups())
    entry = _entry(hass, options=copy.deepcopy(source), minor=2)

    with patch("custom_components.magic_areas.__init__.async_convert_entry") as convert:
        await async_migrate_entry(hass, entry)

    convert.assert_not_called()
    assert dict(entry.options) == source
