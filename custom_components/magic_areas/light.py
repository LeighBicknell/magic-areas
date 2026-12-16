"""Platform file for Magic Area's light entities."""

from dataclasses import dataclass
from datetime import datetime
import logging
from time import monotonic

from homeassistant.components.group.light import FORWARDED_ATTRIBUTES, LightGroup
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Context, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.magic_areas.base.entities import MagicEntity
from custom_components.magic_areas.base.magic import MagicArea
from custom_components.magic_areas.const import (
    AREA_PRIORITY_STATES,
    DATA_LIGHT_GROUPS,
    DEFAULT_LIGHT_GROUP_ACT_ON,
    EMPTY_STRING,
    EVENT_MAGICAREAS_AREA_STATE_CHANGED,
    LIGHT_GROUP_ACT_ON,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    LIGHT_GROUP_ACT_ON_STATE_CHANGE,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_GROUP_DEFAULT_ICON,
    LIGHT_GROUP_ICONS,
    LIGHT_GROUP_STATES,
    MODULE_DATA,
    SIGNAL_LIGHT_GROUP_CHANGE,
    AreaStates,
    ChangeKind,
    LightGroupCategory,
    MagicAreasFeatureInfoLightGroups,
    MagicAreasFeatures,
)
from custom_components.magic_areas.helpers.area import get_area_from_config_entry
from custom_components.magic_areas.util import cleanup_removed_entries

_LOGGER = logging.getLogger(__name__)

PENDING_COMMAND_TTL = 10  # seconds; dimmer transitions report late
SETTLE_GRACE = 1  # seconds; lets sibling groups see the same change

CHANGE_IGNORED = "ignored"
CHANGE_OWN = "own"
CHANGE_PENDING = "pending"
CHANGE_MANUAL = "manual"


@dataclass(frozen=True)
class GroupChange:
    """A classified change on a light group, sent to listeners of that group."""

    kind: ChangeKind
    old_state: str | None = None
    new_state: str | None = None
    context: Context | None = None
    time: datetime | None = None


@dataclass
class PendingCommand:
    """A light command issued by Magic Areas in an area."""

    target: str  # STATE_ON or STATE_OFF
    expires_at: float  # monotonic()


class AreaCommandTracker:
    """Commands Magic Areas issued in one area, shared by the area's light groups.

    A light that belongs to several groups gets one state write carrying only one
    of the commands' contexts, so every group must look up the whole area's commands.
    """

    def __init__(self):
        """Initialize an empty tracker."""
        self._commands = {}  # context id -> PendingCommand

    def register(self, context, target, now):
        """Record a command and drop expired ones."""
        self._commands = {
            key: cmd for key, cmd in self._commands.items() if now < cmd.expires_at
        }
        self._commands[context.id] = PendingCommand(target, now + PENDING_COMMAND_TTL)

    def lookup(self, context, now):
        """Return the unexpired command for this context (or its parent), if any."""
        for context_id in (context.id, context.parent_id):
            command = self._commands.get(context_id)
            if command is not None and now < command.expires_at:
                return command
        return None

    def settle(self, command, now):
        """Shorten a completed command's life so a later manual change is seen."""
        command.expires_at = min(command.expires_at, now + SETTLE_GRACE)


def classify_group_change(command, old_state, new_state):
    """Classify a group state change. Pure function, no hass access.

    `command` is the tracker's match for the event's context, or None.
    """
    if old_state is None or new_state is None:
        return CHANGE_IGNORED
    if old_state.state not in (STATE_ON, STATE_OFF):
        return CHANGE_IGNORED
    if new_state.state not in (STATE_ON, STATE_OFF):
        return CHANGE_IGNORED
    if old_state.state == new_state.state:  # attribute-only
        return CHANGE_IGNORED
    if old_state.attributes.get("restored"):
        return CHANGE_IGNORED
    if command is None:
        return CHANGE_MANUAL
    return CHANGE_OWN if new_state.state == command.target else CHANGE_PENDING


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
        light_group_ids = []
        command_tracker = AreaCommandTracker()

        # Create extended light groups
        registry = hass.data[MODULE_DATA][config_entry.entry_id].setdefault(
            DATA_LIGHT_GROUPS, {}
        )
        for category, category_lights in light_group_categories(area).items():
            _LOGGER.debug(
                "%s: Creating %s group for area with lights: %s",
                area.name,
                category,
                category_lights,
            )
            light_group_object = AreaLightGroup(
                area, category_lights, category, command_tracker=command_tracker
            )
            light_groups.append(light_group_object)
            registry[category] = light_group_object

            # Infer light group entity id from name
            light_group_id = f"{LIGHT_DOMAIN}.magic_areas_light_groups_{area.slug}_{category.lower()}"
            light_group_ids.append(light_group_id)

        _LOGGER.debug(
            "%s: Creating Area light group for area with lights: %s",
            area.name,
            str(light_group_ids),
        )
        light_groups.append(
            AreaLightGroup(
                area,
                light_entities,
                category=LightGroupCategory.ALL,
                child_ids=light_group_ids,
                command_tracker=command_tracker,
            )
        )

    # Create all groups
    if light_groups:
        async_add_entities(light_groups)

    if LIGHT_DOMAIN in area.magic_entities:
        cleanup_removed_entries(
            area.hass, light_groups, area.magic_entities[LIGHT_DOMAIN]
        )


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
    """Magic Light Group."""

    def __init__(
        self, area, entities, category=None, child_ids=None, command_tracker=None
    ):
        """Initialize light group."""

        MagicLightGroup.__init__(self, area, entities, translation_key=category)

        self._child_ids = child_ids

        self.category = category
        self.assigned_states = []
        self.act_on = []

        self.controlling = True
        self._command_tracker = command_tracker or AreaCommandTracker()

        self._icon = LIGHT_GROUP_DEFAULT_ICON

        if self.category and self.category != LightGroupCategory.ALL:
            self._icon = LIGHT_GROUP_ICONS.get(self.category, LIGHT_GROUP_DEFAULT_ICON)

        # Get assigned states
        if self.category and self.category != LightGroupCategory.ALL:
            self.assigned_states = area.feature_config(
                MagicAreasFeatures.LIGHT_GROUPS
            ).get(LIGHT_GROUP_STATES[self.category], [])
            self.act_on = area.feature_config(MagicAreasFeatures.LIGHT_GROUPS).get(
                LIGHT_GROUP_ACT_ON[self.category], DEFAULT_LIGHT_GROUP_ACT_ON
            )

        # Add static attributes
        self._attr_extra_state_attributes["lights"] = self._entity_ids
        self._attr_extra_state_attributes["controlling"] = self.controlling

        if self.category == LightGroupCategory.ALL:
            self._attr_extra_state_attributes["child_ids"] = self._child_ids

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

    async def async_added_to_hass(self) -> None:
        """Restore state and setup listeners."""
        # Get last state
        last_state = await self.async_get_last_state()

        if last_state:
            self.logger.debug(
                "%s: State restored [state=%s]", self.name, last_state.state
            )
            self._attr_is_on = last_state.state == STATE_ON

            if "controlling" in last_state.attributes:
                controlling = last_state.attributes["controlling"]
                # Only trust a stored bool, anything else means control
                self.controlling = (
                    controlling if isinstance(controlling, bool) else True
                )
                self._attr_extra_state_attributes["controlling"] = self.controlling
        else:
            self._attr_is_on = False

        self.schedule_update_ha_state()

        # Setup state change listeners
        await self._setup_listeners()

        await super().async_added_to_hass()

        # Let a Manual switch that was added earlier refresh
        self._notify(ChangeKind.CONTROL)

    async def _setup_listeners(self, _=None) -> None:
        """Set up listeners for area state chagne."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, EVENT_MAGICAREAS_AREA_STATE_CHANGED, self.area_state_changed
            )
        )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [
                    self.entity_id,
                ],
                self.group_state_changed,
            )
        )

    # State Change Handling

    @callback
    def area_state_changed(self, area_id, states_tuple):
        """Handle area state change event."""
        if area_id != self.area.id:
            self.logger.debug(
                "%s: Area state change event not for us. Skipping. (req: %s/self: %s)",
                self.name,
                area_id,
                self.area.id,
            )
            return

        automatic_control = self.is_control_enabled()

        if not automatic_control:
            self.logger.debug(
                "%s: Automatic control for light group is disabled, skipping...",
                self.name,
            )
            return False

        self.logger.debug("%s: Light group detected area state change", self.name)

        # Handle all lights group
        if self.category == LightGroupCategory.ALL:
            return self.state_change_primary(states_tuple)

        # Handle light category
        return self.state_change_secondary(states_tuple)

    def state_change_primary(self, states_tuple):
        """Handle primary state change."""
        # pylint: disable-next=unused-variable
        new_states, lost_states = states_tuple

        # If area clear
        if AreaStates.CLEAR in new_states:
            self.logger.debug("%s: Area is clear, should turn off lights!", self.name)
            self.reset_control()
            return self._turn_off()

        return False

    def state_change_secondary(self, states_tuple):
        """Handle secondary state change."""
        new_states, lost_states = states_tuple

        if AreaStates.CLEAR in new_states:
            self.logger.debug(
                "%s: Area is clear, reset control state and Noop!", self.name
            )
            self.reset_control()
            return False

        if self.area.has_state(AreaStates.BRIGHT):
            # Only turn off lights when bright if the room was already occupied
            if (
                AreaStates.BRIGHT in new_states
                and AreaStates.OCCUPIED not in new_states
            ):
                self._turn_off()
            return False

        # Only react to actual secondary state changes
        if not new_states and not lost_states:
            self.logger.debug("%s: No new or lost states, noop.", self.name)
            return False

        # Do not handle lights that are not tied to a state
        if not self.assigned_states:
            self.logger.debug("%s: No assigned states. noop.", self.name)
            return False

        # If area clear, do nothing (main group will)
        if not self.area.is_occupied():
            self.logger.debug("%s: Area not occupied, ignoring.", self.name)
            return False

        self.logger.debug(
            "%s: Assigned states: %s. New states: %s / Lost states %s",
            self.name,
            str(self.assigned_states),
            str(new_states),
            str(lost_states),
        )

        # Calculate valid states (if area has states we listen to)
        # and check if area is under one or more priority state
        valid_states = [
            state for state in self.assigned_states if self.area.has_state(state)
        ]
        has_priority_states = any(
            self.area.has_state(state) for state in AREA_PRIORITY_STATES
        )
        non_priority_states = [
            state for state in valid_states if state not in AREA_PRIORITY_STATES
        ]

        self.logger.debug(
            "%s: Has priority states? %s. Non-priority states: %s",
            self.name,
            has_priority_states,
            str(non_priority_states),
        )

        # ACT ON Control
        # Do not act on occupancy change if not defined on act_on
        if (
            AreaStates.OCCUPIED in new_states
            and LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE not in self.act_on
        ):
            self.logger.debug(
                "Area occupancy change detected but not configured to act on. Skipping."
            )
            return False

        # Do not act on state change if not defined on act_on
        if (
            AreaStates.OCCUPIED not in new_states
            and LIGHT_GROUP_ACT_ON_STATE_CHANGE not in self.act_on
        ):
            self.logger.debug(
                "Area state change detected but not configured to act on. Skipping."
            )
            return False

        # Prefer priority states when present
        if has_priority_states:
            for non_priority_state in non_priority_states:
                valid_states.remove(non_priority_state)

        if valid_states:
            self.logger.debug(
                "%s: Area has valid states (%s), Group should turn on!",
                self.name,
                str(valid_states),
            )
            return self._turn_on()

        # Only turn lights off if not going into dark state
        if AreaStates.DARK in new_states:
            self.logger.debug(
                "%s: Entering %s state, noop.", self.name, AreaStates.DARK
            )
            return False

        # Turn off if we're a PRIORITY_STATE and we're coming out of it
        out_of_priority_states = [
            state
            for state in AREA_PRIORITY_STATES
            if state in self.assigned_states and state in lost_states
        ]
        if out_of_priority_states:
            return self._turn_off()

        # Do not turn off if no new PRIORITY_STATES
        new_priority_states = [
            state for state in AREA_PRIORITY_STATES if state in new_states
        ]
        if not new_priority_states:
            self.logger.debug("%s: No new priority states. Noop.", self.name)
            return False

        return self._turn_off()

    def relevant_states(self):
        """Return relevant states and remove irrelevant ones (opinionated)."""
        relevant_states = self.area.states.copy()

        if self.area.is_occupied():
            relevant_states.append(AreaStates.OCCUPIED)

        if AreaStates.DARK in relevant_states:
            relevant_states.remove(AreaStates.DARK)

        return relevant_states

    # Light Handling

    def _call_light_service(self, service, target):
        """Call a light service on this group with its own context."""
        ctx = Context()
        self._command_tracker.register(ctx, target, monotonic())
        self.hass.async_create_task(
            self.hass.services.async_call(
                LIGHT_DOMAIN,
                service,
                {ATTR_ENTITY_ID: self.entity_id},
                blocking=True,
                context=ctx,
            )
        )

    def _turn_on(self):
        """Turn on light if it's not already on and if we're controlling it."""
        if not self.controlling:
            return False

        if self.is_on:
            return False

        self._call_light_service(SERVICE_TURN_ON, STATE_ON)

        return True

    def _turn_off(self):
        """Turn off light if it's not already off and we're controlling it."""
        if not self.controlling:
            return False

        if not self.is_on:
            return False

        self._call_light_service(SERVICE_TURN_OFF, STATE_OFF)

        return True

    # Control Release

    def is_control_enabled(self):
        """Check if light control is enabled by checking light control switch state."""
        entity_id = (
            f"{SWITCH_DOMAIN}.magic_areas_light_groups_{self.area.slug}_light_control"
        )

        switch_entity = self.hass.states.get(entity_id)

        if not switch_entity:
            return False

        return switch_entity.state.lower() == STATE_ON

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

    def _set_controlling(self, controlling):
        """Set the controlling flag and write state, rolling back on error."""
        previous = self.controlling
        self.controlling = controlling
        self._attr_extra_state_attributes["controlling"] = controlling
        try:
            self.async_write_ha_state()
        except Exception:
            self.controlling = previous
            self._attr_extra_state_attributes["controlling"] = previous
            raise
        self._notify(ChangeKind.CONTROL)

    def reset_control(self):
        """Reset control status."""
        self._set_controlling(True)
        self.logger.debug("%s: Control Reset.", self.name)

    def take_control(self):
        """Stop controlling this group (manual override)."""
        self._set_controlling(False)
        self.logger.debug("%s: Control taken.", self.name)

    def is_child_controllable(self, entity_id):
        """Check if child entity is controllable."""
        entity_object = self.hass.states.get(entity_id)
        if not entity_object:
            return False
        if "controlling" in entity_object.attributes:
            return entity_object.attributes["controlling"]

        return False

    def handle_group_state_change_primary(self):
        """Handle group state change for primary area state events."""
        controlling = False

        if not self._child_ids:
            return

        for entity_id in self._child_ids:
            if self.is_child_controllable(entity_id):
                controlling = True
                break

        self.controlling = controlling
        self.async_write_ha_state()

    def handle_group_state_change_secondary(self):
        """Handle a manual change: stop controlling."""
        self.controlling = False
        self.logger.debug("%s: Group controlled by something else.", self.name)

    def _is_own_flag_write(self, event):
        """Return True if the event is only this group's controlling flag write.

        reset_control and take_control write state, which comes back here. It
        is not a light change, so it is neither recorded nor acted on.
        """
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if old_state is None or new_state is None:
            return False
        if old_state.state != new_state.state:
            return False
        old_attributes = dict(old_state.attributes)
        new_attributes = dict(new_state.attributes)
        if old_attributes.pop("controlling", None) == new_attributes.pop(
            "controlling", None
        ):
            return False
        return old_attributes == new_attributes

    @callback
    def group_state_changed(self, event):
        """Handle group state change events."""
        if self.category != LightGroupCategory.ALL and self._is_own_flag_write(event):
            return False

        # If area is not occupied, ignore
        if not self.area.is_occupied():
            self.reset_control()
        elif self.category == LightGroupCategory.ALL:
            self.handle_group_state_change_primary()
        else:
            now = monotonic()
            command = self._command_tracker.lookup(event.context, now)
            old_state = event.data.get("old_state")
            new_state = event.data.get("new_state")
            change = classify_group_change(command, old_state, new_state)
            self.logger.debug(
                "%s: group change %s (context=%s)",
                self.name,
                change,
                event.context.id,
            )
            if change == CHANGE_IGNORED:
                self._notify(ChangeKind.IGNORED, old_state, new_state, event.context)
                return False
            if change == CHANGE_OWN:
                self._command_tracker.settle(command, now)
            elif change == CHANGE_MANUAL:
                self.handle_group_state_change_secondary()
                self._notify(ChangeKind.MANUAL, old_state, new_state, event.context)

        # Update attribute
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self.async_write_ha_state()

        return True
