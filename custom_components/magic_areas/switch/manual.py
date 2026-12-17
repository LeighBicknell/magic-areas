"""Manual override switches for light groups."""

from collections.abc import Callable
from dataclasses import dataclass, replace
import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import Event, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from custom_components.magic_areas.base.entities import MagicEntity
from custom_components.magic_areas.base.magic import MagicArea
from custom_components.magic_areas.const import (
    ATTR_MANUAL_LIGHTS,
    DATA_LIGHT_RUNTIME,
    MODULE_DATA,
    SIGNAL_LIGHT_GROUP_CHANGE,
    ChangeKind,
    ChangeOrigin,
    MagicAreasFeatureInfoLightGroupsManual,
    MagicAreasFeatureInfoLightGroupsRecordIgnored,
)
from custom_components.magic_areas.light import GroupChange, light_group_categories
from custom_components.magic_areas.light_control.runtime import TrackerLike
from custom_components.magic_areas.light_control.types import HowManual, TrackerChange
from custom_components.magic_areas.switch.base import SwitchBase

_LOGGER = logging.getLogger(__name__)

RECORD_STRING_FIELDS = ("timestamp", "old_state", "new_state", "context_id")


@dataclass(frozen=True)
class ChangeRecord:
    """Why a light group changed, as shown in a switch attribute."""

    timestamp: str  # ISO 8601 with offset
    old_state: str
    new_state: str
    context_id: str
    origin: ChangeOrigin
    user_name: str | None = None

    def as_dict(self) -> dict[str, str]:
        """Return the record as attribute data, omitting an unknown user name."""
        data = {
            "timestamp": self.timestamp,
            "old_state": self.old_state,
            "new_state": self.new_state,
            "context_id": self.context_id,
            "origin": str(self.origin),
        }
        if self.user_name is not None:
            data["user_name"] = self.user_name
        return data

    @classmethod
    def from_dict(cls, value: Any) -> "ChangeRecord | None":
        """Rebuild a record from attribute data, or return None if invalid."""
        if not isinstance(value, dict):
            return None
        if not all(isinstance(value.get(key), str) for key in RECORD_STRING_FIELDS):
            return None
        user_name = value.get("user_name")
        if user_name is not None and not isinstance(user_name, str):
            return None
        try:
            origin = ChangeOrigin(value.get("origin"))
        except ValueError:
            return None
        try:
            parsed = dt_util.parse_datetime(value["timestamp"])
        except ValueError:  # well-formed but impossible, e.g. month 13
            return None
        if parsed is None or parsed.tzinfo is None:
            return None
        return cls(
            timestamp=value["timestamp"],
            old_state=value["old_state"],
            new_state=value["new_state"],
            context_id=value["context_id"],
            origin=origin,
            user_name=user_name,
        )


def build_record(change: GroupChange, user_name: str | None) -> ChangeRecord:
    """Build a record from a group change notice."""
    context = change.context
    return ChangeRecord(
        timestamp=dt_util.as_local(change.time or dt_util.utcnow()).isoformat(),
        old_state=change.old_state or "unknown",
        new_state=change.new_state or "unknown",
        context_id=context.id if context else "",
        origin=ChangeOrigin.USER if context and context.user_id else ChangeOrigin.OTHER,
        user_name=user_name if context and context.user_id else None,
    )


class ManualOverrideSwitch(MagicEntity, SwitchEntity):
    """On while any light of the category is manual. A view of the light tracker."""

    feature_info = MagicAreasFeatureInfoLightGroupsManual()
    _attr_should_poll = False

    def __init__(self, area: MagicArea, category: str) -> None:
        """Initialize the switch for one light group category."""
        MagicEntity.__init__(
            self, area, domain=SWITCH_DOMAIN, translation_key=f"{category}_manual"
        )
        SwitchEntity.__init__(self)
        self.category = category
        self._group_entity_id = f"light.magic_areas_light_groups_{area.slug}_{category}"
        self._record_entity_id = (
            f"switch.magic_areas_light_groups_{area.slug}_record_ignored_changes"
        )
        self._last_manual: ChangeRecord | None = None
        self._last_ignored: ChangeRecord | None = None
        self._recording = False
        self._last_written_on: bool | None = None
        self._subscribed_tracker: TrackerLike | None = None
        self._unsubscribe_tracker: Callable[[], None] | None = None

    def _runtime(self) -> Any | None:
        """Return the light runtime of the area once it exists."""
        data = self.hass.data.get(MODULE_DATA, {}).get(self.area.hass_config.entry_id)
        return (data or {}).get(DATA_LIGHT_RUNTIME)

    def _tracker(self) -> TrackerLike | None:
        """Return the light tracker once it exists."""
        runtime = self._runtime()
        return runtime.tracker if runtime is not None else None

    def _category_lights(self) -> list[str]:
        """Return the lights of this category, available or not."""
        return light_group_categories(self.area).get(self.category, [])

    def _manual_lights(self) -> list[str]:
        """Return the lights of this category that are manual."""
        tracker = self._tracker()
        if tracker is None:
            return []
        return [
            entity_id
            for entity_id in self._category_lights()
            if tracker.is_manual(entity_id)
        ]

    def _ensure_subscribed(self) -> None:
        """Subscribe to the tracker once it exists (and again if it is replaced)."""
        tracker = self._tracker()
        if tracker is self._subscribed_tracker:
            return
        if self._unsubscribe_tracker is not None:
            self._unsubscribe_tracker()
            self._unsubscribe_tracker = None
        self._subscribed_tracker = tracker
        if tracker is not None:
            self._unsubscribe_tracker = tracker.subscribe(self._handle_tracker_change)

    @callback
    def _handle_tracker_change(self, change: TrackerChange) -> None:
        """Update the state when one of this category's lights changed."""
        if change.lights.intersection(self._category_lights()):
            self._write()

    @property
    def is_on(self) -> bool:
        """Return True while any light of the category is manual."""
        return bool(self._manual_lights())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the manual lights and the recorded changes."""
        attributes: dict[str, Any] = {ATTR_MANUAL_LIGHTS: self._manual_lights()}
        if self._last_manual:
            attributes["last_manual_change"] = self._last_manual.as_dict()
        if self._recording and self._last_ignored:
            attributes["last_ignored_change"] = self._last_ignored.as_dict()
        return attributes

    async def async_added_to_hass(self) -> None:
        """Restore the records and subscribe to the group and Record switch."""
        await super().async_added_to_hass()

        if last_state := await self.async_get_last_state():
            self._last_manual = ChangeRecord.from_dict(
                last_state.attributes.get("last_manual_change")
            )
            self._last_ignored = ChangeRecord.from_dict(
                last_state.attributes.get("last_ignored_change")
            )

        self._recording = self.hass.states.is_state(self._record_entity_id, STATE_ON)
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_LIGHT_GROUP_CHANGE.format(self._group_entity_id),
                self._handle_change,
            )
        )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._record_entity_id], self._handle_record_switch
            )
        )
        self.async_on_remove(self._unsubscribe_all)
        self._ensure_subscribed()
        self._write()

    @callback
    def _unsubscribe_all(self) -> None:
        """Drop the tracker subscription."""
        if self._unsubscribe_tracker is not None:
            self._unsubscribe_tracker()
        self._unsubscribe_tracker = None
        self._subscribed_tracker = None

    def _write(self) -> None:
        """Write state and remember the on/off value written."""
        self._last_written_on = self.is_on
        self.async_write_ha_state()

    async def _user_name(self, user_id: str | None) -> str | None:
        """Return the name of a user, or None if it cannot be resolved."""
        if not user_id:
            return None
        user = await self.hass.auth.async_get_user(user_id)
        return user.name if user else None

    async def _add_user_name(self, field: str, record: ChangeRecord, user_id: str):
        """Add the user name to a record, if it is still the current one."""
        name = await self._user_name(user_id)
        if name and getattr(self, field) is record:
            setattr(self, field, replace(record, user_name=name))
            self._write()

    def _store_record(self, field: str, change: GroupChange) -> None:
        """Store a record for a change, then resolve the user name."""
        record = build_record(change, None)
        setattr(self, field, record)
        self._write()
        if record.origin == ChangeOrigin.USER:
            self.hass.async_create_task(
                self._add_user_name(field, record, change.context.user_id)
            )

    @callback
    def _handle_change(self, change: GroupChange) -> None:
        """Handle a notice from the light group."""
        self._ensure_subscribed()
        if change.kind == ChangeKind.MANUAL:
            self._store_record("_last_manual", change)
        elif change.kind == ChangeKind.IGNORED:
            if self._recording:
                self._store_record("_last_ignored", change)
        elif self.is_on != self._last_written_on:
            self._write()

    @callback
    def _handle_record_switch(self, event: Event) -> None:
        """Track whether ignored changes are being recorded."""
        new_state = event.data["new_state"]
        self._recording = new_state is not None and new_state.state == STATE_ON
        if new_state is None or new_state.state == STATE_OFF:
            self._last_ignored = None
        self._write()

    def _available_tracker(self) -> TrackerLike:
        """Return the light tracker or raise if it is not available."""
        if (tracker := self._tracker()) is None:
            raise HomeAssistantError(f"{self.entity_id}: light control not available")
        self._ensure_subscribed()
        return tracker

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Mark every light of the category manual, unavailable ones included."""
        tracker = self._available_tracker()
        changed = tracker.mark(self._category_lights(), HowManual.MARKED)
        if not changed:
            return

        state = self.hass.states.get(self._group_entity_id)
        state_value = state.state if state else "unknown"
        context = self._context
        self._last_manual = ChangeRecord(
            timestamp=dt_util.as_local(dt_util.utcnow()).isoformat(),
            old_state=state_value,
            new_state=state_value,
            context_id=context.id if context else "",
            origin=ChangeOrigin.SWITCH,
            user_name=await self._user_name(context.user_id if context else None),
        )
        self._write()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Clear the manual lights of the category and apply the rules now."""
        tracker = self._available_tracker()
        tracker.clear(self._category_lights())
        runtime = self._runtime()
        coordinator = runtime.coordinator if runtime is not None else None
        if coordinator is None:
            _LOGGER.warning(
                "%s: manual lights cleared but the rules were not applied: "
                "no coordinator",
                self.entity_id,
            )
            return
        coordinator.apply_rules()


class RecordIgnoredChangesSwitch(SwitchBase):
    """Switch to record changes the light group ignored. Off by default."""

    feature_info = MagicAreasFeatureInfoLightGroupsRecordIgnored()
    _attr_entity_category = EntityCategory.CONFIG
