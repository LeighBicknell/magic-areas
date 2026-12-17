"""Tests for the light rules Repairs notice helpers."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.magic_areas.const import (
    DOMAIN,
    ISSUE_LIGHT_RULES_STATE_ONLY,
    LIGHT_GROUP_CATEGORIES,
)
from custom_components.magic_areas.light_control.issues import (
    async_create_state_only_issue,
    async_delete_state_only_issues,
    issue_id,
)


def _entry(hass: HomeAssistant, entry_id: str = "abc123") -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, entry_id=entry_id)
    entry.add_to_hass(hass)
    return entry


def test_issue_id_format() -> None:
    """Issue id format."""
    assert (
        issue_id("e1", "task_lights")
        == f"{ISSUE_LIGHT_RULES_STATE_ONLY}_e1_task_lights"
    )


async def test_create_issue_names_area_and_category(hass: HomeAssistant) -> None:
    """Create issue names area and category."""
    entry = _entry(hass)
    async_create_state_only_issue(hass, entry, "Kitchen", "overhead_lights")

    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, issue_id(entry.entry_id, "overhead_lights")
    )
    assert issue is not None
    assert issue.is_fixable is False
    assert issue.is_persistent is True
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "light_rules_state_only"
    assert issue.translation_placeholders == {
        "area": "Kitchen",
        "category": "Overhead lights",
    }


async def test_one_issue_per_category_and_repeat_create_keeps_one(
    hass: HomeAssistant,
) -> None:
    """One issue per category and repeat create keeps one."""
    entry = _entry(hass)
    registry = ir.async_get(hass)
    async_create_state_only_issue(hass, entry, "Kitchen", "overhead_lights")
    async_create_state_only_issue(hass, entry, "Kitchen", "overhead_lights")
    async_create_state_only_issue(hass, entry, "Kitchen", "task_lights")

    ids = {i for (d, i) in registry.issues if d == DOMAIN}
    assert ids == {
        issue_id(entry.entry_id, "overhead_lights"),
        issue_id(entry.entry_id, "task_lights"),
    }


async def test_delete_removes_all_four_and_only_this_area(hass: HomeAssistant) -> None:
    """Delete removes all four and only this area."""
    entry = _entry(hass, "a1")
    other = _entry(hass, "b2")
    registry = ir.async_get(hass)
    for category in LIGHT_GROUP_CATEGORIES:
        async_create_state_only_issue(hass, entry, "Kitchen", category)
    async_create_state_only_issue(hass, other, "Hall", "task_lights")

    async_delete_state_only_issues(hass, entry.entry_id)

    for category in LIGHT_GROUP_CATEGORIES:
        assert registry.async_get_issue(DOMAIN, issue_id("a1", category)) is None
    assert registry.async_get_issue(DOMAIN, issue_id("b2", "task_lights")) is not None


async def test_delete_when_absent_is_safe(hass: HomeAssistant) -> None:
    """Delete when absent is safe."""
    async_delete_state_only_issues(hass, "never-created")
    assert not [i for (d, i) in ir.async_get(hass).issues if d == DOMAIN]
