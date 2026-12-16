"""Commands Magic Areas issued to lights, and classification of group changes."""

from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context

from custom_components.magic_areas.const import ChangeKind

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


def light_control_enabled(hass, area) -> bool:
    """Return True if the area's Light_Control_Switch is on."""
    entity_id = f"{SWITCH_DOMAIN}.magic_areas_light_groups_{area.slug}_light_control"
    switch_entity = hass.states.get(entity_id)
    if not switch_entity:
        return False
    return switch_entity.state.lower() == STATE_ON
