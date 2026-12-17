"""Integration tests of the light rules Coordinator on a real area.

A full integration setup with mock lights. Presence and the Sleep, Accent and
Dark inputs are driven through mock sensor states. These tests replace the
removed `test_light_group_basic`.
"""

from __future__ import annotations

import pytest

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.magic_areas.const import (
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS_STATES,
    EVENT_MAGICAREAS_AREA_STATE_CHANGED,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    LIGHT_GROUP_ACT_ON_STATE_CHANGE,
    AreaStates,
)
from custom_components.magic_areas.helpers.area import get_area_from_config_entry
from custom_components.magic_areas.light_control.types import HowManual

from tests.light_rules.rig import (
    ACCENT,
    ACCENT_SENSOR,
    AREA_STATE,
    DARK_SENSOR,
    L1,
    L2,
    L3,
    L4,
    L5,
    L6,
    LIGHT_CONTROL,
    OVERHEAD,
    SLEEP,
    SLEEP_SENSOR,
    TASK,
    build_rig,
    cat,
    group_id,
    manual_switch_id,
    settle,
)

# Arrival and clear


async def test_arrival_turns_on_per_settings(hass: HomeAssistant) -> None:
    """Arrival turns on the categories whose Choice says so, and only those."""
    rig = await build_rig(
        hass,
        [
            cat(OVERHEAD, [L1, L2], normal="occupied"),
            cat(TASK, [L3], normal="off"),
            cat(SLEEP, [L4], normal="off", sleep="occupied"),
        ],
    )
    await rig.arrive()

    assert rig.is_on(L1) and rig.is_on(L2)
    assert not rig.is_on(L3) and not rig.is_on(L4)
    assert sorted(rig.commands) == [("turn_on", L1), ("turn_on", L2)]
    assert rig.reason(L1).startswith(
        "On: Overhead lights (Normally: on while occupied)"
    )
    assert (
        rig.reason(L3, TASK)
        == "Off: no category turns it on (Task lights: Off normally)"
    )
    await rig.stop()


async def test_clear_turns_off_and_resets_manual_lights(hass: HomeAssistant) -> None:
    """Clear resets Manual_Lights first, then applies the rules."""
    rig = await build_rig(hass, [cat(OVERHEAD, [L1, L2], normal="occupied")])
    await rig.arrive()
    await rig.user_turn(L1, False)  # manual, off by hand
    assert rig.tracker.is_manual(L1)
    assert rig.state(manual_switch_id(OVERHEAD)) == STATE_ON
    rig.clear_commands()

    await rig.leave()

    assert not rig.is_on(L1) and not rig.is_on(L2)
    assert rig.tracker.snapshot() == {}
    assert rig.state(manual_switch_id(OVERHEAD)) == STATE_OFF
    assert rig.attributes(group_id(OVERHEAD))["controlling"] is True
    assert rig.commands == [("turn_off", L2)]  # L1 was already off

    # The reset lets the next arrival turn L1 on again
    await rig.arrive()
    assert rig.is_on(L1) and rig.is_on(L2)
    await rig.stop()


# Manual lights while occupied


@pytest.mark.parametrize("change", ["sleep", "accent", "dark", "extended"])
async def test_manual_lights_are_left_alone_while_occupied(
    hass: HomeAssistant, change: str
) -> None:
    """Sleep, Accent, extended and dark changes do not touch a manual light."""
    rig = await build_rig(
        hass,
        [
            cat(
                OVERHEAD,
                [L1],
                normal="occupied",
                sleep="occupied",
                accent="occupied",
                both="occupied",
                dark_only=True,
            ),
            # Follows the change, to show that the rules did run
            cat(
                SLEEP,
                [L4],
                sleep="occupied",
                accent="occupied",
                dark_only=False,
            ),
            cat(TASK, [L3], normal="occupied", sleep="always", accent="always"),
        ],
        secondary_states=True,
    )
    await rig.arrive()
    assert rig.is_on(L1) and rig.is_on(L3) and not rig.is_on(L4)
    await rig.user_turn(L1, False)
    assert rig.tracker.get(L1).how is HowManual.OFF
    rig.clear_commands()

    if change == "sleep":
        await rig.set_sensor(SLEEP_SENSOR, True)
    elif change == "accent":
        await rig.set_sensor(ACCENT_SENSOR, True)
    elif change == "dark":
        await rig.set_sensor(DARK_SENSOR, True)  # bright: the dark gate closes
        await rig.set_sensor(DARK_SENSOR, False)  # dark again: would turn L1 on
    else:
        # The presence sensor reaches Extended on a timer. Set the state and
        # send the event directly instead (the notes forbid patching is_occupied).
        area = get_area_from_config_entry(hass, rig.entry)
        area.states = [*area.states, AreaStates.EXTENDED]
        async_dispatcher_send(
            hass,
            EVENT_MAGICAREAS_AREA_STATE_CHANGED,
            area.id,
            ([AreaStates.EXTENDED], []),
        )
        await settle(hass)

    assert not rig.is_on(L1)
    assert rig.commands_to(L1) == []
    assert rig.tracker.is_manual(L1)
    assert rig.reason(L1).startswith("Manual since ")
    assert "(switched off by hand)" in rig.reason(L1)
    if change == "sleep":
        assert rig.is_on(L4)  # the Sleep category did follow the change
    await rig.stop()


# Manual lights while clear


@pytest.mark.parametrize("change", ["sleep", "accent", "dark"])
async def test_change_while_clear_resets_manual_lights(
    hass: HomeAssistant, change: str
) -> None:
    """A Sleep, Accent or dark change while clear is a reset point."""
    rig = await build_rig(
        hass,
        [cat(OVERHEAD, [L1], normal="occupied", dark_only=False)],
        secondary_states=True,
    )
    await rig.user_turn(L1, True)  # manual while the room is clear
    assert rig.tracker.get(L1).how is HowManual.ON
    assert rig.state(manual_switch_id(OVERHEAD)) == STATE_ON

    sensor, value = {
        "sleep": (SLEEP_SENSOR, True),
        "accent": (ACCENT_SENSOR, True),
        "dark": (DARK_SENSOR, True),
    }[change]
    await rig.set_sensor(sensor, value)

    assert rig.tracker.snapshot() == {}
    assert rig.state(manual_switch_id(OVERHEAD)) == STATE_OFF
    assert not rig.is_on(L1)  # the rules ran: clear means off
    assert rig.commands == [("turn_off", L1)]
    await rig.stop()


async def test_manual_while_clear_is_kept_until_a_reset_point(
    hass: HomeAssistant,
) -> None:
    """Other area changes while clear leave a manual light alone."""
    rig = await build_rig(
        hass, [cat(OVERHEAD, [L1], normal="occupied")], secondary_states=True
    )
    await rig.user_turn(L1, True)
    rig.clear_commands()
    # Light sensor value is no input unless dark_only is set; occupancy is.
    await rig.arrive()
    assert rig.tracker.is_manual(L1)
    assert rig.commands_to(L1) == []
    await rig.stop()


# Arrive-or-clear


async def test_arrive_or_clear_category_holds_its_result(hass: HomeAssistant) -> None:
    """Held categories switch only on arrival and clear."""
    rig = await build_rig(
        hass,
        [
            cat(OVERHEAD, [L1], normal="occupied", sleep="off", arrive_or_clear=True),
            cat(TASK, [L3], normal="occupied", sleep="off", arrive_or_clear=False),
        ],
        secondary_states=True,
    )
    await rig.arrive()
    assert rig.is_on(L1) and rig.is_on(L3)
    assert rig.attributes(group_id(OVERHEAD))["held_result"] == {
        "on": True,
        "trigger": "arrived",
    }
    assert "held_result" not in rig.attributes(group_id(TASK))

    await rig.set_sensor(SLEEP_SENSOR, True)

    assert rig.is_on(L1)  # held
    assert not rig.is_on(L3)  # follows the change
    assert rig.reason(L1).startswith("On: Kept since the room became occupied")

    # Sleep keeps the room occupied for a while, so end it before leaving
    await rig.set_sensor(SLEEP_SENSOR, False)
    assert rig.is_on(L1)  # still held

    await rig.leave()
    assert not rig.is_on(L1)
    assert rig.attributes(group_id(OVERHEAD))["held_result"] == {
        "on": False,
        "trigger": "cleared",
    }

    await rig.arrive()
    assert rig.is_on(L1)
    assert rig.attributes(group_id(OVERHEAD))["held_result"]["trigger"] == "arrived"
    await rig.stop()


# Shared lights


@pytest.mark.parametrize("winner", [OVERHEAD, TASK])
async def test_shared_light_on_wins_with_one_command(
    hass: HomeAssistant, winner: str
) -> None:
    """A light in two categories is on if either wants it on, with one command."""
    on_settings = {"normal": "occupied"}
    rig = await build_rig(
        hass,
        [
            cat(OVERHEAD, [L1, L2], **(on_settings if winner == OVERHEAD else {})),
            cat(TASK, [L2, L3], **(on_settings if winner == TASK else {})),
        ],
    )
    await rig.arrive()

    assert rig.is_on(L2)
    assert rig.commands_to(L2) == ["turn_on"]
    assert rig.reason(L2, OVERHEAD).startswith("On: ")
    assert rig.reason(L2, OVERHEAD) == rig.reason(L2, TASK)
    assert winner.replace("_", " ").capitalize() in rig.reason(L2, TASK)
    await rig.stop()


async def test_shared_light_result_is_deterministic(hass: HomeAssistant) -> None:
    """The same inputs give the same lights and Reasons on every round."""
    rig = await build_rig(
        hass,
        [
            cat(OVERHEAD, [L1, L2], normal="occupied"),
            cat(TASK, [L2, L3], normal="off"),
            cat(ACCENT, [L2], normal="off"),
        ],
    )
    seen = []
    for _ in range(3):
        await rig.arrive()
        arrived = (rig.is_on(L2), rig.reason(L2, TASK))
        await rig.leave()
        cleared = (rig.is_on(L2), rig.reason(L2, TASK))
        seen.append((arrived, cleared))
    assert seen[0] == seen[1] == seen[2]
    assert seen[0][0][0] is True
    assert seen[0][1][0] is False
    await rig.stop()


async def test_one_command_per_light_per_change(hass: HomeAssistant) -> None:
    """Every light is commanded at most once for one area change."""
    rig = await build_rig(
        hass,
        [
            cat(OVERHEAD, [L1, L2], normal="occupied"),
            cat(TASK, [L2, L3], normal="occupied"),
            cat(ACCENT, [L3, L1], normal="occupied"),
        ],
    )
    await rig.arrive()
    assert sorted(rig.commands) == [
        ("turn_on", L1),
        ("turn_on", L2),
        ("turn_on", L3),
    ]
    rig.clear_commands()
    await rig.leave()
    assert sorted(rig.commands) == [
        ("turn_off", L1),
        ("turn_off", L2),
        ("turn_off", L3),
    ]
    await rig.stop()


# Uncategorised lights


@pytest.mark.parametrize("off_when_clear", [True, False])
async def test_uncategorised_lights_on_clear(
    hass: HomeAssistant, off_when_clear: bool
) -> None:
    """Uncategorised lights go off on clear only if the setting is on."""
    rig = await build_rig(
        hass,
        [cat(OVERHEAD, [L1], normal="occupied")],
        uncategorised_off_when_clear=off_when_clear,
        lights_on=[L5, L6],
    )
    await rig.arrive()
    assert rig.is_on(L5) and rig.is_on(L6)  # arrival leaves them alone
    assert rig.commands_to(L5) == []

    await rig.leave()

    assert rig.is_on(L5) is (not off_when_clear)
    assert rig.is_on(L6) is (not off_when_clear)
    assert not rig.is_on(L1)
    assert (rig.commands_to(L5) == ["turn_off"]) is off_when_clear
    # They are never tracked as manual
    await rig.user_turn(L5, True)
    assert not rig.tracker.is_manual(L5)
    await rig.stop()


# Light control switch


async def test_light_control_off_sends_nothing_and_records_nothing(
    hass: HomeAssistant,
) -> None:
    """With Light control off the Coordinator is silent and the watcher records nothing."""
    rig = await build_rig(
        hass, [cat(OVERHEAD, [L1], normal="occupied")], light_control=False
    )
    await rig.arrive()
    assert rig.commands == []
    assert not rig.is_on(L1)

    await rig.user_turn(L1, True)
    await rig.user_turn(L1, False)
    assert rig.tracker.snapshot() == {}
    assert rig.reason(L1) == "Light control is off"
    assert rig.attributes(group_id(OVERHEAD))["manual_lights"] == {}

    await rig.leave()
    assert rig.commands == []
    await rig.stop()


async def test_light_control_on_clears_manual_applies_rules_and_recomputes_held(
    hass: HomeAssistant,
) -> None:
    """Turning Light control on resets manual lights, applies rules, refreshes held."""
    rig = await build_rig(
        hass,
        [
            cat(OVERHEAD, [L1], normal="occupied", sleep="off", arrive_or_clear=True),
            cat(TASK, [L3], normal="occupied", sleep="off"),
        ],
        secondary_states=True,
    )
    await rig.arrive()
    await rig.user_turn(L3, False)
    assert rig.tracker.is_manual(L3)
    assert rig.attributes(group_id(OVERHEAD))["held_result"]["on"] is True

    await rig.light_control(False)
    assert rig.reason(L1) == "Light control is off"
    await rig.set_sensor(SLEEP_SENSOR, True)  # nothing happens while off
    assert rig.is_on(L1)
    rig.clear_commands()

    await rig.light_control(True)

    assert rig.tracker.snapshot() == {}  # manual cleared
    assert not rig.is_on(L1)  # rules applied, Sleep is on
    assert rig.attributes(group_id(OVERHEAD))["held_result"] == {
        "on": False,
        "trigger": "arrived",
    }  # held recomputed
    assert not rig.is_on(L3)
    assert rig.commands == [("turn_off", L1)]
    assert rig.reason(L1).startswith("Off: ")
    await rig.stop()


async def test_reasons_follow_the_light_control_switch(hass: HomeAssistant) -> None:
    """The startup Reason 'Light control is off' is replaced when the switch turns on."""
    rig = await build_rig(
        hass, [cat(OVERHEAD, [L1], normal="occupied")], light_control=None
    )
    assert rig.state(LIGHT_CONTROL) == STATE_OFF
    assert rig.reason(L1) == "Light control is off"

    await rig.light_control(True)
    assert rig.reason(L1).startswith(
        "Off: no category turns it on (Overhead lights: On while occupied"
    )

    await rig.light_control(False)
    assert rig.reason(L1) == "Light control is off"
    await rig.stop()


# Manual switch


async def test_manual_switch_on_and_off(hass: HomeAssistant) -> None:
    """Manual on marks the category, sends nothing, and off hands it back."""
    rig = await build_rig(
        hass,
        [cat(OVERHEAD, [L1, L2], normal="occupied", sleep="off")],
        secondary_states=True,
    )
    await rig.arrive()
    rig.clear_commands()

    await rig.switch(manual_switch_id(OVERHEAD), True)
    assert rig.commands == []
    assert rig.state(manual_switch_id(OVERHEAD)) == STATE_ON
    assert set(rig.tracker.snapshot()) == {L1, L2}
    assert rig.tracker.get(L1).how is HowManual.MARKED
    assert rig.attributes(group_id(OVERHEAD))["controlling"] is False
    assert rig.reason(L1).endswith("(set to manual)")

    await rig.set_sensor(SLEEP_SENSOR, True)  # manual lights are left alone
    assert rig.is_on(L1) and rig.commands == []

    await rig.switch(manual_switch_id(OVERHEAD), False)
    assert rig.tracker.snapshot() == {}
    assert not rig.is_on(L1) and not rig.is_on(L2)  # rules applied: Sleep is off
    assert sorted(rig.commands) == [("turn_off", L1), ("turn_off", L2)]
    assert rig.state(manual_switch_id(OVERHEAD)) == STATE_OFF
    await rig.stop()


# Restart


async def test_restart_restores_state_and_applies_no_rules(
    hass: HomeAssistant,
) -> None:
    """Restored manual lights and held results survive, and startup sends nothing."""
    restored = [
        State(LIGHT_CONTROL, STATE_ON),
        # The area state as it was before the restart (no change to react to)
        State(AREA_STATE, STATE_ON, {"states": ["occupied", "dark"]}),
        State(
            group_id(OVERHEAD),
            STATE_ON,
            {
                "manual_lights": {
                    L2: {"since": "2026-12-01T10:00:00+00:00", "how": "off"}
                },
                "held_result": {"on": True, "trigger": "arrived"},
            },
        ),
    ]
    rig = await build_rig(
        hass,
        [
            cat(
                OVERHEAD,
                [L1, L2],
                normal="occupied",
                sleep="off",
                arrive_or_clear=True,
            ),
            cat(TASK, [L3], normal="occupied"),
        ],
        light_control=None,
        motion_on=True,
        restored=restored,
        lights_on=[L1],
        keep_startup_commands=True,
    )

    assert rig.state(LIGHT_CONTROL) == STATE_ON
    assert rig.state(AREA_STATE) == STATE_ON
    assert rig.commands == []  # nothing applied at startup
    assert rig.is_on(L1) and not rig.is_on(L3) and not rig.is_on(L2)
    assert set(rig.tracker.snapshot()) == {L2}
    assert rig.tracker.get(L2).how is HowManual.OFF
    group = rig.runtime.groups[OVERHEAD]
    assert group.held_result is not None and group.held_result.on is True
    assert rig.reason(L1).startswith("On: Kept since the room became occupied")
    assert rig.reason(L2).startswith("Manual since ")

    # A real change afterwards is handled
    await rig.leave()
    assert not rig.is_on(L1)
    assert rig.tracker.snapshot() == {}
    await rig.stop()


# Migration from an old style entry


@pytest.mark.parametrize(
    "act_on",
    [
        [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
        [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE, LIGHT_GROUP_ACT_ON_STATE_CHANGE],
    ],
)
async def test_old_style_entry_behaves_like_before(
    hass: HomeAssistant, act_on: list[str]
) -> None:
    """An entry saved by the old version migrates and gives the old behaviour."""
    old_config = {
        CONF_OVERHEAD_LIGHTS: [L1],
        CONF_OVERHEAD_LIGHTS_STATES: [AreaStates.OCCUPIED],
        CONF_OVERHEAD_LIGHTS_ACT_ON: act_on,
        CONF_TASK_LIGHTS: [L3],
        CONF_TASK_LIGHTS_STATES: [],
        CONF_TASK_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
    }
    rig = await build_rig(
        hass,
        feature_config=old_config,
        entry_version=(2, 1),
        secondary_states=True,
    )
    assert "light_rules" in str(rig.entry.options or rig.entry.data)
    assert rig.entry.minor_version == 2

    await rig.arrive()
    assert rig.is_on(L1)
    assert not rig.is_on(L3)  # no states: never on

    await rig.set_sensor(SLEEP_SENSOR, True)
    # Acting on state changes turns the group off when Sleep is not in its states
    assert rig.is_on(L1) is (LIGHT_GROUP_ACT_ON_STATE_CHANGE not in act_on)
    await rig.set_sensor(SLEEP_SENSOR, False)

    await rig.leave()
    assert not rig.is_on(L1)
    await rig.stop()


# Reasons


async def test_reasons_are_published_for_manual_clear_and_switch_changes(
    hass: HomeAssistant,
) -> None:
    """The `reasons` attribute follows manual, clear and switch changes."""
    rig = await build_rig(hass, [cat(OVERHEAD, [L1], normal="occupied")])
    await rig.arrive()
    assert rig.reason(L1) == "On: Overhead lights (Normally: on while occupied)"

    await rig.user_turn(L1, False)
    assert rig.reason(L1).startswith("Manual since ")
    assert rig.reason(L1).endswith("(switched off by hand)")

    await rig.leave()
    assert rig.reason(L1) == (
        "Off: no category turns it on "
        "(Overhead lights: On while occupied (room is clear))"
    )

    await rig.light_control(False)
    assert rig.reason(L1) == "Light control is off"
    # The All_Lights_Group shows the same Reasons
    assert (
        rig.attributes(group_id("all_lights"))["reasons"][L1] == "Light control is off"
    )
    await rig.stop()
