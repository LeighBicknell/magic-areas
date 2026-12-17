"""Tests for the attributes, restore and tracker updates of the light groups."""

# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import itertools
import logging
import random
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import EVENT_CALL_SERVICE, EVENT_STATE_CHANGED, STATE_OFF
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.magic_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACT_ON,
    CONF_TASK_LIGHTS_STATES,
    DATA_LIGHT_RUNTIME,
    DOMAIN,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    MODULE_DATA,
    SIGNAL_LIGHT_GROUP_CHANGE,
    AreaStates,
    ChangeKind,
)
from custom_components.magic_areas.light import (
    held_from_attr,
    held_to_attr,
    reasons_from_attr,
)
from custom_components.magic_areas.light_control.types import (
    HeldResult,
    HowManual,
    Trigger,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockLight

LIGHT_1 = "light.mock_light_1"
LIGHT_2 = "light.mock_light_2"
LIGHT_3 = "light.mock_light_3"
LIGHT_4 = "light.mock_light_4"  # in the area but in no category
OVERHEAD_LIGHTS = (LIGHT_1, LIGHT_2)
OVERHEAD = f"light.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_overhead_lights"
TASK = f"light.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_task_lights"
ALL = f"light.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_all_lights"
SINCE = "2026-12-01T10:00:00+00:00"


def make_entry(*, manual_override: bool = False) -> MockConfigEntry:
    """Return an entry with two overhead lights and one task light."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    features: dict[str, Any] = {
        CONF_FEATURE_LIGHT_GROUPS: {
            CONF_OVERHEAD_LIGHTS: list(OVERHEAD_LIGHTS),
            CONF_OVERHEAD_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
            CONF_OVERHEAD_LIGHTS_STATES: [AreaStates.OCCUPIED],
            CONF_TASK_LIGHTS: [LIGHT_3],
            CONF_TASK_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
            CONF_TASK_LIGHTS_STATES: [AreaStates.OCCUPIED],
        }
    }
    if manual_override:
        features["manual_override"] = {}
    data[CONF_ENABLED_FEATURES] = features
    return MockConfigEntry(domain=DOMAIN, data=data)


async def add_lights(hass: HomeAssistant) -> None:
    """Create four mock lights in the default area."""
    await setup_mock_entities(
        hass,
        LIGHT_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                MockLight(
                    name=f"mock_light_{index}",
                    state="off",
                    unique_id=f"unique_light_{index}",
                )
                for index in range(1, 5)
            ]
        },
    )


def manual_attr(*lights: str, how: str = "on") -> dict[str, dict[str, str]]:
    """Return a `manual_lights` attribute value."""
    return {light: {"since": SINCE, "how": how} for light in lights}


def runtime_of(hass: HomeAssistant, entry: MockConfigEntry):
    """Return the light runtime of the entry."""
    return hass.data[MODULE_DATA][entry.entry_id][DATA_LIGHT_RUNTIME]


@pytest.fixture(name="entry")
def entry_fixture() -> MockConfigEntry:
    """Entry fixture."""
    return make_entry()


async def start(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    restored: dict[str, dict[str, Any]] | None = None,
):
    """Create the lights, restore the given group attributes and set up."""
    if restored:
        mock_restore_cache(
            hass,
            [State(group_id, STATE_OFF, attrs) for group_id, attrs in restored.items()],
        )
    await add_lights(hass)
    await init_integration(hass, [entry])
    return runtime_of(hass, entry)


# Properties


# Feature: magic-areas-light-rules, Property 18: Held result round trip
@pytest.mark.parametrize(
    ("on", "trigger"),
    list(itertools.product([True, False], [Trigger.ARRIVED, Trigger.CLEARED])),
)
def test_held_result_round_trip(on: bool, trigger: Trigger) -> None:
    """Requirements 15.8 to 15.10: saving then restoring a Held_Result is lossless."""
    held = HeldResult(on=on, trigger=trigger)
    attr = held_to_attr(held)
    assert attr == {"on": on, "trigger": trigger.value}
    assert held_from_attr(attr) == held


@pytest.mark.parametrize(
    "value",
    [
        "x",
        1,
        [],
        {},
        {"on": 1, "trigger": "arrived"},
        {"on": True},
        {"on": True, "trigger": "other"},
        {"on": True, "trigger": "bogus"},
        {"on": True, "trigger": None},
    ],
)
def test_held_result_bad_values_are_dropped(value: Any, caplog) -> None:
    """Held result bad values are dropped."""
    with caplog.at_level(logging.WARNING):
        assert held_from_attr(value) is None
    assert "held_result" in caplog.text


def test_held_result_missing_is_none(caplog) -> None:
    """Held result missing is none."""
    with caplog.at_level(logging.WARNING):
        assert held_from_attr(None) is None
    assert caplog.text == ""


@pytest.mark.parametrize("held", [None, True, False])
async def test_held_result_survives_a_restart(
    hass: HomeAssistant, entry: MockConfigEntry, held: bool | None
) -> None:
    """The stored attribute of a real group restores to the same Held_Result."""
    stored = None if held is None else {"on": held, "trigger": "cleared"}
    runtime = await start(
        hass, entry, {OVERHEAD: {"held_result": stored} if stored else {}}
    )
    group = runtime.groups["overhead_lights"]
    expected = None if held is None else HeldResult(held, Trigger.CLEARED)
    assert group.held_result == expected
    attributes = hass.states.get(OVERHEAD).attributes
    assert ("held_result" in attributes) is (held is not None)
    if held is not None:
        assert attributes["held_result"] == stored
    await shutdown_integration(hass, [entry])


# Feature: magic-areas-light-rules, Property 19: `controlling` mirrors the manual lights
@pytest.mark.parametrize("seed", [19, 1919])
async def test_controlling_mirrors_manual_lights(
    hass: HomeAssistant, entry: MockConfigEntry, seed: int
) -> None:
    """Requirements 16.1 to 16.3 and D8, over random mark and clear sequences."""
    runtime = await start(hass, entry)
    tracker = runtime.tracker
    overhead = runtime.groups["overhead_lights"]
    task = runtime.groups["task_lights"]
    rng = random.Random(seed)
    for _ in range(200):
        lights = rng.sample([LIGHT_1, LIGHT_2, LIGHT_3], rng.randint(1, 3))
        if rng.random() < 0.5:
            tracker.mark(lights, rng.choice(list(HowManual)))
        else:
            tracker.clear(lights)
        await hass.async_block_till_done()

        overhead_manual = any(tracker.is_manual(light) for light in OVERHEAD_LIGHTS)
        task_manual = tracker.is_manual(LIGHT_3)
        assert overhead.controlling is (not overhead_manual)
        assert task.controlling is (not task_manual)
        assert runtime.all_group.controlling is (not (overhead_manual and task_manual))
        for group_id, controlling in (
            (OVERHEAD, not overhead_manual),
            (TASK, not task_manual),
            (ALL, not (overhead_manual and task_manual)),
        ):
            attributes = hass.states.get(group_id).attributes
            assert attributes["controlling"] is controlling
        expected_manual = {
            light for light in OVERHEAD_LIGHTS if tracker.is_manual(light)
        }
        assert (
            set(hass.states.get(OVERHEAD).attributes["manual_lights"])
            == expected_manual
        )
    await shutdown_integration(hass, [entry])


# Examples


async def test_fresh_groups_have_the_design_attributes(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Fresh groups have the design attributes."""
    runtime = await start(hass, entry)

    attributes = hass.states.get(OVERHEAD).attributes
    assert attributes["lights"] == [LIGHT_1, LIGHT_2]
    assert attributes["controlling"] is True
    assert attributes["manual_lights"] == {}
    # The Coordinator publishes its Reasons at startup ("Light control is off"
    # until the switch is turned on), so only the shape is fixed here.
    assert set(attributes["reasons"]) <= {LIGHT_1, LIGHT_2}
    assert all(isinstance(text, str) for text in attributes["reasons"].values())
    assert "held_result" not in attributes
    assert "child_ids" not in attributes

    all_attributes = hass.states.get(ALL).attributes
    assert all_attributes["child_ids"] == [OVERHEAD, TASK]
    assert all_attributes["controlling"] is True
    assert set(all_attributes["lights"]) == {LIGHT_1, LIGHT_2, LIGHT_3, LIGHT_4}
    assert runtime.all_group.entity_id == ALL
    assert set(runtime.groups) == {"overhead_lights", "task_lights"}
    await shutdown_integration(hass, [entry])


@pytest.mark.parametrize("manual_override", [True, False])
async def test_manual_lights_are_restored_with_or_without_manual_override(
    hass: HomeAssistant, manual_override: bool
) -> None:
    """Manual lights are restored with or without manual override."""
    entry = make_entry(manual_override=manual_override)
    runtime = await start(
        hass,
        entry,
        {
            OVERHEAD: {
                "controlling": False,
                "manual_lights": manual_attr(LIGHT_2, how="off"),
            }
        },
    )

    record = runtime.tracker.get(LIGHT_2)
    assert record is not None
    assert record.how is HowManual.OFF
    assert record.since == datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert not runtime.tracker.is_manual(LIGHT_1)
    attributes = hass.states.get(OVERHEAD).attributes
    assert attributes["controlling"] is False
    assert attributes["manual_lights"] == manual_attr(LIGHT_2, how="off")
    # The other category still controls, so the All_Lights_Group does too (D8)
    assert hass.states.get(ALL).attributes["controlling"] is True
    await shutdown_integration(hass, [entry])


async def test_all_group_is_not_controlling_when_every_group_is_manual(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """All group is not controlling when every group is manual."""
    runtime = await start(
        hass,
        entry,
        {
            OVERHEAD: {"manual_lights": manual_attr(LIGHT_1)},
            TASK: {"manual_lights": manual_attr(LIGHT_3)},
        },
    )
    assert runtime.all_group.controlling is False
    assert hass.states.get(ALL).attributes["controlling"] is False
    await shutdown_integration(hass, [entry])


async def test_legacy_controlling_false_marks_all_lights(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Requirement 16.3: `controlling` false without `manual_lights`."""
    before = datetime.now(UTC)
    runtime = await start(hass, entry, {OVERHEAD: {"controlling": False}})

    for light in OVERHEAD_LIGHTS:
        record = runtime.tracker.get(light)
        assert record is not None
        assert record.how is HowManual.MARKED
        assert before - timedelta(minutes=1) <= record.since <= datetime.now(UTC)
    assert not runtime.tracker.is_manual(LIGHT_3)
    attributes = hass.states.get(OVERHEAD).attributes
    assert attributes["controlling"] is False
    assert set(attributes["manual_lights"]) == set(OVERHEAD_LIGHTS)
    await shutdown_integration(hass, [entry])


async def test_legacy_controlling_true_marks_nothing(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Legacy controlling true marks nothing."""
    runtime = await start(hass, entry, {OVERHEAD: {"controlling": True}})
    assert runtime.tracker.snapshot() == {}
    await shutdown_integration(hass, [entry])


async def test_stored_manual_lights_win_over_legacy_controlling(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Stored manual lights win over legacy controlling."""
    runtime = await start(
        hass,
        entry,
        {OVERHEAD: {"controlling": False, "manual_lights": manual_attr(LIGHT_1)}},
    )
    assert set(runtime.tracker.snapshot()) == {LIGHT_1}
    await shutdown_integration(hass, [entry])


async def test_bad_stored_values_are_dropped_with_a_warning(
    hass: HomeAssistant, entry: MockConfigEntry, caplog
) -> None:
    """Bad stored values are dropped with a warning."""
    stored = {
        "manual_lights": {
            LIGHT_1: {"since": "not a date", "how": "on"},
            LIGHT_2: {"since": SINCE, "how": "bogus"},
        },
        "reasons": {LIGHT_1: 5, LIGHT_2: "Kept on."},
        "held_result": {"on": "yes", "trigger": "arrived"},
    }
    with caplog.at_level(logging.WARNING):
        runtime = await start(hass, entry, {OVERHEAD: stored})

    assert runtime.tracker.snapshot() == {}
    group = runtime.groups["overhead_lights"]
    assert group.held_result is None
    attributes = hass.states.get(OVERHEAD).attributes
    assert attributes["controlling"] is True
    # The bad stored Reason (5) is dropped on restore. The Coordinator then
    # writes the real Reasons over the stored ones.
    assert 5 not in attributes["reasons"].values()
    assert set(attributes["reasons"]) <= {LIGHT_1, LIGHT_2}
    assert "malformed" in caplog.text
    await shutdown_integration(hass, [entry])


async def test_malformed_attribute_types_are_dropped(
    hass: HomeAssistant, entry: MockConfigEntry, caplog
) -> None:
    """Malformed attribute types are dropped."""
    stored = {"manual_lights": ["light.x"], "reasons": "text", "held_result": []}
    with caplog.at_level(logging.WARNING):
        runtime = await start(hass, entry, {OVERHEAD: stored})
    assert runtime.tracker.snapshot() == {}
    reasons = hass.states.get(OVERHEAD).attributes["reasons"]
    assert reasons != "text"
    assert set(reasons) <= {LIGHT_1, LIGHT_2}
    await shutdown_integration(hass, [entry])


async def test_reload_drops_lights_that_left_the_group(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Requirement 15.6: lights not in the group are dropped from both attributes."""
    stored = {
        "manual_lights": manual_attr(LIGHT_1, LIGHT_3, LIGHT_4, "light.gone"),
        "reasons": {LIGHT_1: "a", LIGHT_3: "b", LIGHT_4: "c", "light.gone": "d"},
    }
    runtime = await start(hass, entry, {OVERHEAD: stored})

    assert set(runtime.tracker.snapshot()) == {LIGHT_1}
    attributes = hass.states.get(OVERHEAD).attributes
    assert set(attributes["manual_lights"]) == {LIGHT_1}
    # Stored Reasons of lights that left the group are gone. The Coordinator
    # has since replaced the stored text of the lights that stayed.
    assert set(attributes["reasons"]) <= set(OVERHEAD_LIGHTS)
    assert "light.gone" not in attributes["reasons"]
    await shutdown_integration(hass, [entry])


async def test_all_group_does_not_restore_manual_lights(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """All group does not restore manual lights."""
    runtime = await start(
        hass,
        entry,
        {ALL: {"controlling": False, "manual_lights": manual_attr(LIGHT_1)}},
    )
    assert runtime.tracker.snapshot() == {}
    await shutdown_integration(hass, [entry])


async def test_update_reasons_and_held_write_state_only_if_changed(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Update reasons and held write state only if changed."""
    runtime = await start(hass, entry)
    group = runtime.groups["overhead_lights"]
    writes: list[Event] = []
    hass.bus.async_listen(
        EVENT_STATE_CHANGED,
        lambda event: (
            writes.append(event) if event.data["entity_id"] == OVERHEAD else None
        ),
    )

    reasons = {LIGHT_1: "Off, because."}
    group.update_reasons(reasons)
    await hass.async_block_till_done()
    assert len(writes) == 1
    assert hass.states.get(OVERHEAD).attributes["reasons"] == reasons

    # The same reasons, and a reason of a light outside the group, change nothing
    group.update_reasons(dict(reasons))
    group.update_reasons({**reasons, LIGHT_3: "other group"})
    await hass.async_block_till_done()
    assert len(writes) == 1
    assert hass.states.get(OVERHEAD).attributes["reasons"] == reasons

    held = HeldResult(True, Trigger.ARRIVED)
    group.update_held(held)
    group.update_held(held)
    await hass.async_block_till_done()
    assert len(writes) == 2
    assert hass.states.get(OVERHEAD).attributes["held_result"] == {
        "on": True,
        "trigger": "arrived",
    }

    group.update_held(None)
    await hass.async_block_till_done()
    assert len(writes) == 3
    assert "held_result" not in hass.states.get(OVERHEAD).attributes
    await shutdown_integration(hass, [entry])


async def test_tracker_changes_rewrite_state_and_send_control_notices(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Tracker changes rewrite state and send control notices."""
    runtime = await start(hass, entry)
    notices: list[ChangeKind] = []
    async_dispatcher_connect(
        hass,
        SIGNAL_LIGHT_GROUP_CHANGE.format(OVERHEAD),
        lambda change: notices.append(change.kind),
    )

    runtime.tracker.mark([LIGHT_1], HowManual.MARKED)
    await hass.async_block_till_done()
    assert notices == [ChangeKind.CONTROL]
    assert hass.states.get(OVERHEAD).attributes["controlling"] is False

    # A light of another category does not touch this group
    runtime.tracker.mark([LIGHT_3], HowManual.MARKED)
    await hass.async_block_till_done()
    assert notices == [ChangeKind.CONTROL]

    runtime.tracker.clear_all()
    await hass.async_block_till_done()
    assert notices == [ChangeKind.CONTROL, ChangeKind.CONTROL]
    assert hass.states.get(OVERHEAD).attributes["controlling"] is True
    await shutdown_integration(hass, [entry])


async def test_restore_sends_a_control_notice_for_the_manual_switch(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Restored manual state shows on the Manual switch (task 7.1 note)."""
    entry = make_entry(manual_override=True)
    await start(hass, entry, {OVERHEAD: {"manual_lights": manual_attr(LIGHT_1)}})
    switch = hass.states.get(
        f"switch.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_overhead_lights_manual"
    )
    assert switch is not None
    assert switch.state == "on"
    await shutdown_integration(hass, [entry])


async def test_groups_send_no_service_calls(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Groups send no service calls."""
    calls: list[Event] = []
    hass.bus.async_listen(
        EVENT_CALL_SERVICE,
        lambda event: (
            calls.append(event) if event.data.get("domain") == LIGHT_DOMAIN else None
        ),
    )
    runtime = await start(hass, entry, {OVERHEAD: {"controlling": False}})
    group = runtime.groups["overhead_lights"]
    group.update_reasons({LIGHT_1: "x"})
    group.update_held(HeldResult(False, Trigger.CLEARED))
    runtime.tracker.mark([LIGHT_3], HowManual.ON)
    runtime.tracker.clear_all()
    await hass.async_block_till_done()
    assert calls == []
    await shutdown_integration(hass, [entry])


def test_reasons_from_attr_keeps_only_text_entries(caplog) -> None:
    """Reasons from attr keeps only text entries."""
    with caplog.at_level(logging.WARNING):
        assert reasons_from_attr({"a": "x", "b": 1, 2: "y"}) == {"a": "x"}
        assert reasons_from_attr(None) == {}
        assert reasons_from_attr("x") == {}
