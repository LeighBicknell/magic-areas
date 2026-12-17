"""Test-only oracle: the OLD light group rules, copied from commit 719f1e2.

`LegacyCategoryGroup.state_change_secondary` is a verbatim copy of
`AreaLightGroup.state_change_secondary` from `custom_components/magic_areas/light.py`
at 719f1e2. Do not edit the method body. It runs against a fake area and records
`_turn_on`, `_turn_off` and `reset_control` calls instead of sending commands.
"""

from __future__ import annotations

from collections.abc import Iterable
import logging

from custom_components.magic_areas.const import (
    AREA_PRIORITY_STATES,
    DEFAULT_LIGHT_GROUP_ACT_ON,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    LIGHT_GROUP_ACT_ON_STATE_CHANGE,
    AreaStates,
)


class FakeLegacyArea:
    """Fake area: a set of state strings and an occupied flag."""

    def __init__(self, states: Iterable[str], occupied: bool) -> None:
        """Store the current states and occupancy."""
        self.states = list(states)
        self.occupied = occupied

    def has_state(self, state: str) -> bool:
        """Return True if the area is in the state."""
        return state in self.states

    def is_occupied(self) -> bool:
        """Return True if the area is occupied."""
        return self.occupied


class LegacyCategoryGroup:
    """The old category light group, reduced to what the rules read."""

    def __init__(
        self,
        area: FakeLegacyArea,
        assigned_states: Iterable[str],
        act_on: Iterable[str] = tuple(DEFAULT_LIGHT_GROUP_ACT_ON),
        *,
        controlling: bool = True,
        is_on: bool = True,
    ) -> None:
        """Create the group. `is_on` is irrelevant to the recorded calls here."""
        self.area = area
        self.assigned_states = list(assigned_states)
        self.act_on = list(act_on)
        self.name = "legacy"
        self.logger = logging.getLogger(__name__)
        self.controlling = controlling
        self.is_on = is_on
        self.calls: list[str] = []

    def reset_control(self) -> None:
        """Record a control reset."""
        self.calls.append("reset_control")

    def _turn_on(self) -> bool:
        """Record a turn on."""
        self.calls.append("turn_on")
        return True

    def _turn_off(self) -> bool:
        """Record a turn off."""
        self.calls.append("turn_off")
        return True

    # --- verbatim copy from 719f1e2 starts here ---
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

    # --- verbatim copy ends here ---


def run_legacy(
    *,
    assigned_states: Iterable[str],
    act_on: Iterable[str],
    area_states: Iterable[str],
    occupied: bool,
    new_states: Iterable[str],
    lost_states: Iterable[str] = (),
) -> list[str]:
    """Run the old rules once and return the recorded calls."""
    area = FakeLegacyArea(area_states, occupied)
    group = LegacyCategoryGroup(area, assigned_states, act_on)
    group.state_change_secondary((list(new_states), list(lost_states)))
    return group.calls
