"""Repairs notices for the light rules upgrade."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from custom_components.magic_areas.const import (
    DOMAIN,
    ISSUE_LIGHT_RULES_STATE_ONLY,
    LIGHT_GROUP_CATEGORIES,
)


def issue_id(entry_id: str, category: str) -> str:
    """Return the issue id for an area (config entry) and light category."""
    return f"{ISSUE_LIGHT_RULES_STATE_ONLY}_{entry_id}_{category}"


def _display_name(category: str) -> str:
    """Return a readable name such as "overhead lights"."""
    return category.replace("_", " ")


@callback
def async_create_state_only_issue(
    hass: HomeAssistant, entry: ConfigEntry, area_name: str, category: str
) -> None:
    """Create the notice for an old "act on state only" category."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry.entry_id, category),
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_LIGHT_RULES_STATE_ONLY,
        translation_placeholders={
            "area": area_name,
            "category": _display_name(category),
        },
    )


@callback
def async_delete_state_only_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the notices of all four categories of an area. Safe if absent."""
    for category in LIGHT_GROUP_CATEGORIES:
        ir.async_delete_issue(hass, DOMAIN, issue_id(entry_id, category))
