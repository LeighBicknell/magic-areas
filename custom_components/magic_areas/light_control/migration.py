"""Convert stored light group settings to light rules on upgrade."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_NAME
from homeassistant.core import HomeAssistant, callback

from custom_components.magic_areas.const import (
    AREA_TYPE_META,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_TYPE,
)
from custom_components.magic_areas.light_control.conversion import (
    convert_feature_config,
)
from custom_components.magic_areas.light_control.issues import (
    async_create_state_only_issue,
)

_LOGGER = logging.getLogger(__name__)


def _light_groups_in(source: Any) -> dict[str, Any] | None:
    """Return the light groups feature config of a data or options mapping."""
    features = source.get(CONF_ENABLED_FEATURES) if source else None
    if not isinstance(features, dict):
        return None
    light_groups = features.get(CONF_FEATURE_LIGHT_GROUPS)
    return light_groups if isinstance(light_groups, dict) else None


@callback
def async_convert_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Add `light_rules` to the entry's light groups config.

    Options are preferred over data, like `MagicArea` does. Old keys are kept.
    Any unexpected error is logged and leaves the entry unchanged.
    """
    try:
        use_options = _light_groups_in(entry.options) is not None
        source = entry.options if use_options else entry.data
        light_groups = _light_groups_in(source)
        if light_groups is None:
            return

        merged_type = entry.options.get(CONF_TYPE, entry.data.get(CONF_TYPE))
        result = convert_feature_config(
            light_groups, is_meta=merged_type == AREA_TYPE_META
        )

        if result.feature_config != light_groups:
            features = {
                **source[CONF_ENABLED_FEATURES],
                CONF_FEATURE_LIGHT_GROUPS: result.feature_config,
            }
            new_source = {**source, CONF_ENABLED_FEATURES: features}
            if use_options:
                hass.config_entries.async_update_entry(entry, options=new_source)
            else:
                hass.config_entries.async_update_entry(entry, data=new_source)

        area_name = str(entry.data.get(ATTR_NAME, entry.title))
        for category in result.state_only_categories:
            async_create_state_only_issue(hass, entry, area_name, category)
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        _LOGGER.exception(
            "%s: Could not convert the light group settings to light rules, "
            "keeping the old settings",
            entry.data.get(ATTR_NAME, entry.entry_id),
        )
