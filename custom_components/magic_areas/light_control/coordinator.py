"""The light rules Coordinator (stub, filled in by component E)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from ..base.magic import MagicArea
    from .runtime import AreaLightRuntime


async def async_setup_coordinator(
    hass: HomeAssistant,
    config_entry: ConfigEntry[Any],
    area: MagicArea,
    runtime: AreaLightRuntime,
) -> None:
    """Set up the Coordinator for an area. Stub: does nothing."""
