"""Platform file for Magic Area's light entities."""

from collections.abc import Mapping, Sequence
from datetime import datetime
import logging
from typing import Any

from homeassistant.components.group.light import FORWARDED_ATTRIBUTES, LightGroup
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_ON, STATE_ON
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.magic_areas.base.entities import MagicEntity
from custom_components.magic_areas.base.magic import MagicArea
from custom_components.magic_areas.const import (
    ATTR_CONTROLLING,
    ATTR_HELD_RESULT,
    ATTR_MANUAL_LIGHTS,
    ATTR_REASONS,
    DATA_LIGHT_GROUPS,
    DATA_LIGHT_RUNTIME,
    EMPTY_STRING,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_GROUP_DEFAULT_ICON,
    LIGHT_GROUP_ICONS,
    MODULE_DATA,
    SIGNAL_LIGHT_GROUP_CHANGE,
    ChangeKind,
    LightGroupCategory,
    MagicAreasFeatureInfoLightGroups,
    MagicAreasFeatures,
)
from custom_components.magic_areas.helpers.area import get_area_from_config_entry
from custom_components.magic_areas.light_control.commands import (  # noqa: F401  # pylint: disable=unused-import
    CHANGE_IGNORED,
    CHANGE_MANUAL,
    CHANGE_OWN,
    CHANGE_PENDING,
    PENDING_COMMAND_TTL,
    SETTLE_GRACE,
    AreaCommandTracker,
    GroupChange,
    PendingCommand,
    classify_group_change,
)
from custom_components.magic_areas.light_control.coordinator import (
    async_setup_coordinator,
)
from custom_components.magic_areas.light_control.runtime import AreaLightRuntime
from custom_components.magic_areas.light_control.tracker import (
    LightTracker,
    records_from_attr,
    records_to_attr,
)
from custom_components.magic_areas.light_control.types import (
    HeldResult,
    HowManual,
    ManualRecord,
    Trigger,
)
from custom_components.magic_areas.light_control.watcher import LightChangeWatcher
from custom_components.magic_areas.util import cleanup_removed_entries

_LOGGER = logging.getLogger(__name__)

# The attributes of a group that this module writes and keeps up to date
_OWN_ATTRIBUTES = (
    "lights",
    ATTR_CONTROLLING,
    ATTR_MANUAL_LIGHTS,
    ATTR_REASONS,
    ATTR_HELD_RESULT,
    "child_ids",
)


def held_to_attr(held: HeldResult) -> dict[str, Any]:
    """Return the `held_result` attribute value of a Held_Result."""
    return {"on": held.on, "trigger": held.trigger.value}


def held_from_attr(value: Any) -> HeldResult | None:
    """Read a Held_Result from an attribute value. Invalid values give None."""
    if value is None:
        return None
    if isinstance(value, Mapping):
        on = value.get("on")
        trigger = value.get("trigger")
        if isinstance(on, bool) and isinstance(trigger, str):
            try:
                parsed = Trigger(trigger)
            except ValueError:
                parsed = None
            if parsed in (Trigger.ARRIVED, Trigger.CLEARED):
                return HeldResult(on=on, trigger=parsed)  # type: ignore[arg-type]
    _LOGGER.warning("Ignoring malformed held_result value: %r", value)
    return None


def reasons_from_attr(value: Any) -> dict[str, str]:
    """Read the `reasons` attribute value. Invalid entries are dropped."""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        _LOGGER.warning("Ignoring malformed reasons value: %r", value)
        return {}
    reasons: dict[str, str] = {}
    for entity_id, reason in value.items():
        if isinstance(entity_id, str) and isinstance(reason, str):
            reasons[entity_id] = reason
        else:
            _LOGGER.warning("Dropping malformed reasons entry: %r", entity_id)
    return reasons


def light_group_categories(area):
    """Return the configured light categories of an area and their lights.

    A category is included only if at least one of its lights exists in the area.
    """
    light_entities = [e["entity_id"] for e in area.entities.get(LIGHT_DOMAIN, [])]
    categories = {}
    for category in LIGHT_GROUP_CATEGORIES:
        category_lights = [
            light_entity
            for light_entity in area.feature_config(
                MagicAreasFeatures.LIGHT_GROUPS
            ).get(category, {})
            if light_entity in light_entities
        ]
        if category_lights:
            categories[category] = category_lights
    return categories


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up the area light config entry."""

    area: MagicArea | None = get_area_from_config_entry(hass, config_entry)
    assert area is not None

    # Check feature availability
    if not area.has_feature(MagicAreasFeatures.LIGHT_GROUPS):
        return

    # Check if there are any lights
    if not area.has_entities(LIGHT_DOMAIN):
        _LOGGER.debug("%s: No %s entities for area.", area.name, LIGHT_DOMAIN)
        return

    light_entities = [e["entity_id"] for e in area.entities[LIGHT_DOMAIN]]

    light_groups = []

    # Create light groups
    if area.is_meta():
        light_groups.append(
            MagicLightGroup(
                area, light_entities, translation_key=LightGroupCategory.ALL
            )
        )
    else:
        entry_data = hass.data[MODULE_DATA][config_entry.entry_id]
        runtime = AreaLightRuntime(
            commands=AreaCommandTracker(), tracker=LightTracker()
        )
        entry_data[DATA_LIGHT_RUNTIME] = runtime

        # Create extended light groups
        registry = entry_data.setdefault(DATA_LIGHT_GROUPS, {})
        categories = light_group_categories(area)
        for category, category_lights in categories.items():
            _LOGGER.debug(
                "%s: Creating %s group for area with lights: %s",
                area.name,
                category,
                category_lights,
            )
            light_group_object = AreaLightGroup(
                area, category_lights, category, runtime=runtime
            )
            light_groups.append(light_group_object)
            registry[category] = light_group_object
            runtime.groups[category] = light_group_object

        children = list(runtime.groups.values())
        _LOGGER.debug(
            "%s: Creating Area light group for area with lights: %s",
            area.name,
            [child.entity_id for child in children],
        )
        all_group = AreaLightGroup(
            area,
            light_entities,
            category=LightGroupCategory.ALL,
            runtime=runtime,
            children=children,
        )
        light_groups.append(all_group)
        runtime.all_group = all_group

    # Create all groups
    if light_groups:
        async_add_entities(light_groups)

    if LIGHT_DOMAIN in area.magic_entities:
        cleanup_removed_entries(
            area.hass, light_groups, area.magic_entities[LIGHT_DOMAIN]
        )

    if not area.is_meta():
        watcher = LightChangeWatcher(
            hass,
            area,
            runtime.tracker,
            runtime.commands,
            categories=categories,
            group_entity_ids={
                category: group.entity_id for category, group in runtime.groups.items()
            },
        )
        config_entry.async_on_unload(watcher.async_start())
        await async_setup_coordinator(hass, config_entry, area, runtime)


class MagicLightGroup(MagicEntity, LightGroup):
    """Magic Light Group for Meta-areas."""

    feature_info = MagicAreasFeatureInfoLightGroups()

    def __init__(self, area, entities, translation_key: str | None = None):
        """Initialize parent class and state."""
        MagicEntity.__init__(
            self, area, domain=LIGHT_DOMAIN, translation_key=translation_key
        )
        LightGroup.__init__(
            self,
            name=EMPTY_STRING,
            unique_id=self.unique_id,
            entity_ids=entities,
            mode=False,
        )
        delattr(self, "_attr_name")

    def _get_active_lights(self) -> list[str]:
        """Return list of lights that are on."""
        active_lights = []
        for entity_id in self._entity_ids:
            light_state = self.hass.states.get(entity_id)
            if not light_state:
                continue
            if light_state.state == STATE_ON:
                active_lights.append(entity_id)

        return active_lights

    async def async_turn_on(self, **kwargs) -> None:
        """Forward the turn_on command to all lights in the light group."""

        data = {
            key: value for key, value in kwargs.items() if key in FORWARDED_ATTRIBUTES
        }

        # Get active lights or default to all lights
        active_lights = self._get_active_lights() or self._entity_ids
        _LOGGER.debug(
            "%s: restricting call to active lights: %s",
            self.area.name,
            str(active_lights),
        )

        data[ATTR_ENTITY_ID] = active_lights

        _LOGGER.debug("%s: Forwarded turn_on command: %s", self.area.name, data)

        await self.hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            data,
            blocking=True,
            context=self._context,
        )


class AreaLightGroup(MagicLightGroup):
    """Light group of an area category. It shows state and sends no commands."""

    def __init__(
        self,
        area,
        entities,
        category=None,
        *,
        runtime: AreaLightRuntime,
        children: Sequence["AreaLightGroup"] | None = None,
    ):
        """Initialize light group."""

        MagicLightGroup.__init__(self, area, entities, translation_key=category)

        self.category = category
        self.lights: tuple[str, ...] = tuple(entities)
        self._runtime = runtime
        self._children: tuple[AreaLightGroup, ...] = tuple(children or ())
        self._reasons: dict[str, str] = {}
        self._held: HeldResult | None = None

        self._icon = LIGHT_GROUP_DEFAULT_ICON

        if self.category and self.category != LightGroupCategory.ALL:
            self._icon = LIGHT_GROUP_ICONS.get(self.category, LIGHT_GROUP_DEFAULT_ICON)

        self.logger.debug(
            "%s: Light group (%s) created with entities: %s",
            self.area.name,
            category,
            str(self._entity_ids),
        )

    @property
    def icon(self):
        """Return the icon to be used for this entity."""
        return self._icon

    @property
    def _is_all_group(self) -> bool:
        """Return True for the All_Lights_Group."""
        return self.category == LightGroupCategory.ALL

    @property
    def _tracker(self) -> Any:
        """Return the light tracker of the area."""
        return self._runtime.tracker

    @property
    def controlling(self) -> bool:
        """Return True while none of the lights is manual.

        The All_Lights_Group is controlling if any child group is, or if it has
        no children.
        """
        if self._is_all_group:
            if not self._children:
                return True
            return any(child.controlling for child in self._children)
        return not any(self._tracker.is_manual(light) for light in self.lights)

    @property
    def held_result(self) -> HeldResult | None:
        """Return the Held_Result of the category, if any."""
        return self._held

    def _manual_records(self) -> dict[str, ManualRecord]:
        """Return the records of the manual lights of this group."""
        records = {}
        for light in self.lights:
            record = self._tracker.get(light)
            if record is not None:
                records[light] = record
        return records

    def _own_attributes(self) -> dict[str, Any]:
        """Return the attributes this group writes."""
        attributes: dict[str, Any] = {
            "lights": list(self.lights),
            ATTR_CONTROLLING: self.controlling,
            ATTR_MANUAL_LIGHTS: records_to_attr(self._manual_records()),
            ATTR_REASONS: dict(self._reasons),
        }
        if self._held is not None:
            attributes[ATTR_HELD_RESULT] = held_to_attr(self._held)
        if self._is_all_group:
            attributes["child_ids"] = [child.entity_id for child in self._children]
        return attributes

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        attributes = {
            key: value
            for key, value in self._attr_extra_state_attributes.items()
            if key not in _OWN_ATTRIBUTES
        }
        attributes.update(self._own_attributes())
        return attributes

    @callback
    def _write_if_changed(self) -> None:
        """Write state if one of this group's attributes differs from the state."""
        if self.hass is None or not self.entity_id:
            return
        current = self.hass.states.get(self.entity_id)
        wanted = self._own_attributes()
        if current is not None:
            written = {
                key: current.attributes[key]
                for key in _OWN_ATTRIBUTES
                if key in current.attributes
            }
            if written == wanted:
                return
        self.async_write_ha_state()

    @callback
    def update_reasons(self, reasons: Mapping[str, str]) -> None:
        """Set the Reasons of the lights of this group. Writes state if changed."""
        self._reasons = {
            light: reasons[light] for light in self.lights if light in reasons
        }
        self._write_if_changed()

    @callback
    def update_held(self, held: HeldResult | None) -> None:
        """Set the Held_Result of this group. Writes state if changed."""
        self._held = held
        self._write_if_changed()

    def _restore_manual(self, last_state) -> None:
        """Put the manual lights of the last state into the tracker."""
        own_lights = set(self.lights)
        configured = {
            light for group in self._runtime.groups.values() for light in group.lights
        }
        self._tracker.forget_except(configured)

        attributes = last_state.attributes
        if ATTR_MANUAL_LIGHTS in attributes:
            records = records_from_attr(attributes[ATTR_MANUAL_LIGHTS])
            records = {
                light: record
                for light, record in records.items()
                if light in own_lights
            }
        elif attributes.get(ATTR_CONTROLLING) is False:
            # Stored before manual_lights existed: every light was under manual control
            since: datetime = last_state.last_updated
            records = {
                light: ManualRecord(since=since, how=HowManual.MARKED)
                for light in self.lights
            }
        else:
            records = {}
        self._tracker.restore(records)

    async def async_added_to_hass(self) -> None:
        """Restore state and subscribe to the tracker."""
        last_state = await self.async_get_last_state()

        if last_state:
            self.logger.debug(
                "%s: State restored [state=%s]", self.name, last_state.state
            )
            self._attr_is_on = last_state.state == STATE_ON

            if not self._is_all_group:
                self._restore_manual(last_state)
                self._reasons = {
                    light: reason
                    for light, reason in reasons_from_attr(
                        last_state.attributes.get(ATTR_REASONS)
                    ).items()
                    if light in self.lights
                }
                if ATTR_HELD_RESULT in last_state.attributes:
                    self._held = held_from_attr(last_state.attributes[ATTR_HELD_RESULT])
        else:
            self._attr_is_on = False

        self.async_on_remove(self._tracker.subscribe(self._handle_tracker_change))

        await super().async_added_to_hass()

        self.schedule_update_ha_state()

        # Let a Manual switch that was added earlier refresh
        self._notify(ChangeKind.CONTROL)

    @callback
    def _handle_tracker_change(self, change) -> None:
        """Rewrite state and tell listeners when a light of this group changed."""
        if not change.lights.intersection(self.lights):
            return
        self._write_if_changed()
        self._notify(ChangeKind.CONTROL)

    def _notify(self, kind, old_state=None, new_state=None, context=None):
        """Tell listeners of this group about a classified change."""
        if self.hass is None:
            return
        async_dispatcher_send(
            self.hass,
            SIGNAL_LIGHT_GROUP_CHANGE.format(self.entity_id),
            GroupChange(
                kind=kind,
                old_state=old_state.state if old_state else None,
                new_state=new_state.state if new_state else None,
                context=context,
                time=new_state.last_updated if new_state else None,
            ),
        )
