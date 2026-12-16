"""Magic Areas Util Functions.

Small helper functions that are used more than once.
"""

from collections.abc import Mapping, Sequence
import logging
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_registry import async_get as entityreg_async_get

from custom_components.magic_areas.const import CONFIGURABLE_AREA_STATE_MAP

_LOGGER = logging.getLogger(__name__)


def cleanup_removed_entries(
    hass: HomeAssistant, entity_list: Sequence[Entity], old_ids: list[dict[str, str]]
) -> None:
    """Clean up old magic entities."""
    new_ids = [entity.entity_id for entity in entity_list]
    _LOGGER.debug(
        "Checking for cleanup. Old entity list: %s, New entity list: %s",
        old_ids,
        new_ids,
    )
    entity_registry = entityreg_async_get(hass)
    for entity_dict in old_ids:
        entity_id = entity_dict[ATTR_ENTITY_ID]
        if entity_id in new_ids:
            continue
        _LOGGER.debug("Cleaning up old entity %s", entity_id)
        entity_registry.async_remove(entity_id)


def configured_state_entity(
    secondary_states: Mapping[str, Any] | None, state: str
) -> str | None:
    """Return the entity id set for ``state`` in a secondary-states dict.

    Returns None when the state has no entity setting (for example
    ``occupied``), the key is missing, or the value is empty.
    """
    key = CONFIGURABLE_AREA_STATE_MAP.get(state)
    if key is None or not secondary_states:
        return None
    entity = secondary_states.get(key)
    return entity if entity else None


def is_state_configured(secondary_states: Mapping[str, Any] | None, state: str) -> bool:
    """Return True if ``state`` has an entity set in a secondary-states dict."""
    return configured_state_entity(secondary_states, state) is not None
