"""The light rules Coordinator.

One Coordinator per non-meta area. It reads the area's facts, asks the pure
rules which lights should be on, and sends one command per light that needs to
change. The category groups only display what the Coordinator publishes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
import logging
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Context, Event, EventStateChangedData, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .commands import light_control_enabled
from .rules import (
    changed_inputs,
    evaluate_area,
    is_reset_point,
    trigger_from_state_changes,
)
from .settings import load_all
from .types import (
    AreaEvaluation,
    AreaFacts,
    CategorySettings,
    HeldResult,
    Presence,
    TrackerChange,
    Trigger,
)
from custom_components.magic_areas.const import (
    CONF_EXTENDED_TIME,
    DEFAULT_EXTENDED_TIME,
    LIGHT_GROUP_CATEGORIES,
    AreaStates,
    MagicAreasEvents,
    MagicAreasFeatures,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from ..base.magic import MagicArea
    from .runtime import AreaLightRuntime

_LOGGER = logging.getLogger(__name__)

_UNCOMMANDABLE = ("unavailable", "unknown")


def facts_from_area(area: MagicArea) -> AreaFacts:
    """Read the facts the rules need from the area."""
    if area.has_state(AreaStates.OCCUPIED):
        presence = (
            Presence.EXTENDED
            if area.has_state(AreaStates.EXTENDED)
            else Presence.OCCUPIED
        )
    else:
        presence = Presence.CLEAR

    try:
        extended_time = int(area.config.get(CONF_EXTENDED_TIME, DEFAULT_EXTENDED_TIME))
    except (TypeError, ValueError):
        extended_time = DEFAULT_EXTENDED_TIME

    return AreaFacts(
        presence=presence,
        sleep=area.has_state(AreaStates.SLEEP),
        accent=area.has_state(AreaStates.ACCENT),
        dark=area.has_state(AreaStates.DARK),
        has_sleep_entity=area.has_configured_state(AreaStates.SLEEP),
        has_accent_entity=area.has_configured_state(AreaStates.ACCENT),
        has_dark_entity=area.has_configured_state(AreaStates.DARK),
        extended_time=extended_time,
    )


class LightCoordinator:
    """Decides every light of an area and commands the lights that differ."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry[Any],
        area: MagicArea,
        runtime: AreaLightRuntime,
        *,
        categories: Mapping[str, CategorySettings],
        uncategorised_lights: list[str],
        uncategorised_off_when_clear: bool,
    ) -> None:
        """Initialize the Coordinator."""
        self.hass = hass
        self.config_entry = config_entry
        self.area = area
        self.runtime = runtime
        self._categories = tuple(categories.values())
        self._uncategorised_lights = tuple(uncategorised_lights)
        self._uncategorised_off_when_clear = uncategorised_off_when_clear
        self._switch_entity_id = (
            f"{SWITCH_DOMAIN}.magic_areas_light_groups_{area.slug}_light_control"
        )

    # Setup

    @callback
    def async_start(self) -> Callable[[], None]:
        """Start listening. Return the function that stops everything."""
        unsubscribers: list[Callable[[], None]] = [
            async_dispatcher_connect(
                self.hass, MagicAreasEvents.AREA_STATE_CHANGED, self._area_state_changed
            ),
            async_track_state_change_event(
                self.hass, [self._switch_entity_id], self._switch_changed
            ),
            self.runtime.tracker.subscribe(self._tracker_changed),
        ]
        cancel_start = async_at_started(self.hass, self._started)
        if cancel_start is not None:
            unsubscribers.append(cancel_start)

        @callback
        def stop() -> None:
            for unsubscribe in unsubscribers:
                unsubscribe()

        return stop

    @callback
    def _started(self, _hass: HomeAssistant) -> None:
        """Publish the Reasons once Home Assistant is running. Sends no commands."""
        self.publish_reasons()

    # Listeners

    @callback
    def _area_state_changed(
        self, area_id: str, states_tuple: tuple[list[str], list[str]]
    ) -> None:
        """Handle an area state change."""
        if area_id != self.area.id:
            return
        new_states, lost_states = states_tuple
        if not new_states and not lost_states:
            return
        if not light_control_enabled(self.hass, self.area):
            return

        facts = facts_from_area(self.area)
        trigger = trigger_from_state_changes(new_states, lost_states)
        changed = changed_inputs(new_states, lost_states)
        if is_reset_point(trigger, facts, changed):
            self.runtime.tracker.clear_all()

        self._apply(trigger, facts)

        if trigger == Trigger.CLEARED and self._uncategorised_off_when_clear:
            for light in self._uncategorised_lights:
                self._command(light, False)

    @callback
    def _switch_changed(self, event: Event[EventStateChangedData]) -> None:
        """Handle a change of the Light_Control_Switch."""
        old_state = event.data["old_state"]
        new_state = event.data["new_state"]
        turned_on = (
            old_state is not None
            and old_state.state == STATE_OFF
            and new_state is not None
            and new_state.state == STATE_ON
        )
        if turned_on:
            self.runtime.tracker.clear_all()
            self.apply_rules(refresh_held=True)
        else:
            self.publish_reasons()

    @callback
    def _tracker_changed(self, _change: TrackerChange) -> None:
        """Republish the Reasons when the manual lights change. Sends no commands."""
        self.publish_reasons()

    # Rules

    def _held_results(self) -> dict[str, HeldResult]:
        """Return the Held_Results stored in the category groups."""
        held: dict[str, HeldResult] = {}
        for category, group in self.runtime.groups.items():
            result = group.held_result
            if result is not None:
                held[category] = result
        return held

    def _evaluate(
        self,
        trigger: Trigger,
        facts: AreaFacts,
        held: Mapping[str, HeldResult],
    ) -> AreaEvaluation:
        """Evaluate the area now."""
        return evaluate_area(
            self._categories,
            facts,
            trigger,
            held,
            self.runtime.tracker.snapshot(),
            light_control_on=light_control_enabled(self.hass, self.area),
            now=dt_util.utcnow(),
            tz=dt_util.get_default_time_zone(),
        )

    @callback
    def apply_rules(self, *, refresh_held: bool = False) -> None:
        """Apply the rules now, with Trigger other (or a fresh Held_Result)."""
        facts = facts_from_area(self.area)
        if refresh_held:
            trigger = (
                Trigger.CLEARED if facts.presence == Presence.CLEAR else Trigger.ARRIVED
            )
        else:
            trigger = Trigger.OTHER
        self._apply(trigger, facts, refresh_held=refresh_held)

    def _apply(
        self, trigger: Trigger, facts: AreaFacts, *, refresh_held: bool = False
    ) -> None:
        """Evaluate, store Held_Results, command the lights that differ, publish."""
        held = {} if refresh_held else self._held_results()
        evaluation = self._evaluate(trigger, facts, held)

        for category, result in evaluation.held.items():
            group = self.runtime.groups.get(category)
            if group is not None:
                group.update_held(result)

        for entity_id, decision in evaluation.lights.items():
            if decision.state is not None:
                self._command(entity_id, decision.state)

        self.publish_reasons()

    @callback
    def publish_reasons(self) -> None:
        """Write the Reasons of every light to the groups. Sends no commands."""
        evaluation = self._evaluate(
            Trigger.OTHER, facts_from_area(self.area), self._held_results()
        )
        reasons = {
            entity_id: decision.reason
            for entity_id, decision in evaluation.lights.items()
        }
        for group in self.runtime.groups.values():
            group.update_reasons(reasons)
        if self.runtime.all_group is not None:
            self.runtime.all_group.update_reasons(reasons)

    # Commands

    def _command(self, entity_id: str, on: bool) -> None:
        """Send one command to one light if its state differs."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in _UNCOMMANDABLE:
            return
        target = STATE_ON if on else STATE_OFF
        if state.state == target:
            return

        context = Context()
        self.runtime.commands.register(context, target, monotonic())
        self.hass.async_create_task(
            self._call_service(entity_id, on, context),
            name=f"magic_areas light rules {entity_id}",
        )

    async def _call_service(self, entity_id: str, on: bool, context: Context) -> None:
        """Call light.turn_on or light.turn_off for one light."""
        try:
            await self.hass.services.async_call(
                LIGHT_DOMAIN,
                SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
                context=context,
            )
        except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            _LOGGER.exception(
                "%s: Could not switch %s %s",
                self.area.name,
                entity_id,
                "on" if on else "off",
            )


async def async_setup_coordinator(
    hass: HomeAssistant,
    config_entry: ConfigEntry[Any],
    area: MagicArea,
    runtime: AreaLightRuntime,
) -> None:
    """Set up the Coordinator for an area."""
    if area.is_meta():
        return

    area_lights = [e["entity_id"] for e in area.entities.get(LIGHT_DOMAIN, [])]
    if not area_lights:
        return

    feature_config = area.feature_config(MagicAreasFeatures.LIGHT_GROUPS)
    settings, uncategorised_off_when_clear = load_all(feature_config)

    categories: dict[str, CategorySettings] = {}
    categorised: set[str] = set()
    for category in LIGHT_GROUP_CATEGORIES:
        category_settings = settings[category]
        lights = tuple(
            light for light in category_settings.lights if light in area_lights
        )
        if not lights:
            continue
        categories[category] = replace(category_settings, lights=lights)
        categorised.update(lights)

    uncategorised = [light for light in area_lights if light not in categorised]
    if not categories and not uncategorised:
        return

    coordinator = LightCoordinator(
        hass,
        config_entry,
        area,
        runtime,
        categories=categories,
        uncategorised_lights=uncategorised,
        uncategorised_off_when_clear=uncategorised_off_when_clear,
    )
    runtime.coordinator = coordinator
    config_entry.async_on_unload(coordinator.async_start())
