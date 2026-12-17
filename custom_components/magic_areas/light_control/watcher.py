"""Watches the categorised lights of an area for manual changes."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import logging
from time import monotonic

from homeassistant.const import STATE_ON
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event

from .commands import (
    CHANGE_MANUAL,
    CHANGE_OWN,
    CHANGE_PENDING,
    AreaCommandTracker,
    GroupChange,
    classify_group_change,
    light_control_enabled,
)
from .tracker import LightTracker
from .types import HowManual
from custom_components.magic_areas.const import SIGNAL_LIGHT_GROUP_CHANGE, ChangeKind

_LOGGER = logging.getLogger(__name__)


class LightChangeWatcher:
    """Classifies state changes of categorised lights and marks manual ones."""

    def __init__(
        self,
        hass: HomeAssistant,
        area,
        tracker: LightTracker,
        commands: AreaCommandTracker,
        *,
        categories: Mapping[str, Sequence[str]],
        group_entity_ids: Mapping[str, str],
    ) -> None:
        """Initialise the watcher.

        `categories` maps a category to its lights. `group_entity_ids` maps a
        category to the entity id of its Category_Group.
        """
        self.hass = hass
        self.area = area
        self.tracker = tracker
        self.commands = commands
        self._groups_by_light: dict[str, list[str]] = {}
        for category, lights in categories.items():
            group_id = group_entity_ids.get(category)
            if group_id is None:
                continue
            for light in lights:
                groups = self._groups_by_light.setdefault(light, [])
                if group_id not in groups:
                    groups.append(group_id)

    @callback
    def async_start(self) -> Callable[[], None]:
        """Start tracking the categorised lights. Return the unsubscribe function."""
        if not self._groups_by_light:
            return lambda: None
        return async_track_state_change_event(
            self.hass, list(self._groups_by_light), self._handle_event
        )

    @callback
    def _handle_event(self, event: Event[EventStateChangedData]) -> None:
        """Classify one light state change."""
        entity_id = event.data["entity_id"]
        groups = self._groups_by_light.get(entity_id)
        if not groups:
            return
        if not light_control_enabled(self.hass, self.area):
            return

        old_state = event.data["old_state"]
        new_state = event.data["new_state"]
        now = monotonic()
        command = self.commands.lookup(event.context, now)
        change = classify_group_change(command, old_state, new_state)

        if change == CHANGE_OWN:
            self.commands.settle(command, now)
            return
        if change == CHANGE_PENDING:
            return

        if change == CHANGE_MANUAL:
            how = HowManual.ON if new_state.state == STATE_ON else HowManual.OFF
            self.tracker.mark([entity_id], how, since=new_state.last_updated)
            kind = ChangeKind.MANUAL
        else:
            kind = ChangeKind.IGNORED

        notice = GroupChange(
            kind=kind,
            old_state=old_state.state if old_state else None,
            new_state=new_state.state if new_state else None,
            context=event.context,
            time=new_state.last_updated if new_state else None,
        )
        for group_id in groups:
            async_dispatcher_send(
                self.hass, SIGNAL_LIGHT_GROUP_CHANGE.format(group_id), notice
            )
