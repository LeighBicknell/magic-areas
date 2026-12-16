"""Manual override switches for light groups."""

from dataclasses import dataclass, replace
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
    DATA_LIGHT_GROUPS,
    MODULE_DATA,
    SIGNAL_LIGHT_GROUP_CHANGE,
    ChangeKind,
    ChangeOrigin,
    MagicAreasFeatureInfoLightGroupsManual,
    MagicAreasFeatureInfoLightGroupsRecordIgnored,
)
from custom_components.magic_areas.light import AreaLightGroup, GroupChange
from custom_components.magic_areas.switch.base import SwitchBase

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
    """On while a light group is under manual control. A view of its flag."""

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

    def _group(self) -> AreaLightGroup | None:
        """Return the light group once it exists and has been added."""
        data = self.hass.data.get(MODULE_DATA, {}).get(self.area.hass_config.entry_id)
        group = (data or {}).get(DATA_LIGHT_GROUPS, {}).get(self.category)
        return group if group is not None and group.hass is not None else None

    @property
    def is_on(self) -> bool:
        """Return True while the group is not under Magic Areas control."""
        group = self._group()
        return group is not None and not group.controlling

    @property
    def extra_state_attributes(self) -> dict[str, dict[str, str]]:
        """Return the recorded changes."""
        attributes = {}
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
        self._write()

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

    def _available_group(self) -> AreaLightGroup:
        """Return the light group or raise if it is not available."""
        if (group := self._group()) is None:
            raise HomeAssistantError(f"{self.entity_id}: light group not available")
        return group

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Take control of the group away from Magic Areas."""
        group = self._available_group()
        if not group.controlling:
            return
        try:
            group.take_control()
        except Exception as err:
            raise HomeAssistantError(f"Control not taken: {err}") from err

        state = self.hass.states.get(group.entity_id)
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
        """Hand control of the group back to Magic Areas."""
        group = self._available_group()
        if group.controlling:
            return
        try:
            group.reset_control()
        except Exception as err:
            raise HomeAssistantError(f"Control not handed back: {err}") from err


class RecordIgnoredChangesSwitch(SwitchBase):
    """Switch to record changes the light group ignored. Off by default."""

    feature_info = MagicAreasFeatureInfoLightGroupsRecordIgnored()
    _attr_entity_category = EntityCategory.CONFIG
