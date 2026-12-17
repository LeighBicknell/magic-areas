"""Unit tests for the light rules Coordinator (fake area, real tracker, fake light service)."""

# pylint: disable=protected-access

from __future__ import annotations

import random
from time import monotonic
from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.magic_areas.const import AreaStates, MagicAreasEvents
from custom_components.magic_areas.light_control.commands import AreaCommandTracker
from custom_components.magic_areas.light_control.coordinator import (
    LightCoordinator,
    async_setup_coordinator,
    facts_from_area,
)
from custom_components.magic_areas.light_control.runtime import AreaLightRuntime
from custom_components.magic_areas.light_control.tracker import LightTracker
from custom_components.magic_areas.light_control.types import HowManual, Presence

AREA_ID = "kitchen"
SWITCH_ID = f"switch.magic_areas_light_groups_{AREA_ID}_light_control"
OVERHEAD = ["light.o1", "light.o2"]
TASK = ["light.t1", "light.o2"]  # light.o2 is in two categories
UNCAT = ["light.u1", "light.u2"]


class FakeGroup:
    """Records what the Coordinator writes to a group."""

    def __init__(self) -> None:
        """Start with nothing written."""
        self.held_result = None
        self.reasons: dict[str, str] = {}
        self.held_calls = 0

    def update_held(self, held) -> None:
        """Record the held result."""
        self.held_result = held
        self.held_calls += 1

    def update_reasons(self, reasons) -> None:
        """Record the reasons."""
        self.reasons = dict(reasons)


class FakeArea:
    """The parts of MagicArea that the Coordinator reads."""

    def __init__(self, lights: list[str], feature: dict[str, Any], meta=False) -> None:
        """Create an area with the given lights and Light groups feature config."""
        self.id = AREA_ID
        self.slug = AREA_ID
        self.name = "Kitchen"
        self.config: dict[str, Any] = {}
        self.states: list[str] = []
        self.entities = {"light": [{"entity_id": light} for light in lights]}
        self._feature = feature
        self._meta = meta
        self.configured: set[str] = set()

    def is_meta(self) -> bool:
        """Return whether this is a meta area."""
        return self._meta

    def feature_config(self, _feature) -> dict[str, Any]:
        """Return the Light groups feature config."""
        return self._feature

    def has_state(self, state) -> bool:
        """Return whether the area is in the state."""
        return state in self.states

    def has_configured_state(self, state) -> bool:
        """Return whether the state is configured."""
        return state in self.configured


class Env:
    """A started Coordinator and the commands it sent."""

    def __init__(self, hass: HomeAssistant, feature: dict[str, Any] | None = None):
        """Create the area, runtime and recording light services."""
        self.hass = hass
        feature = (
            feature
            if feature is not None
            else {
                "overhead_lights": OVERHEAD,
                "task_lights": TASK,
                "light_rules": {
                    "version": 1,
                    "categories": {
                        "task_lights": {
                            "choices": dict.fromkeys(
                                ("normal", "sleep", "accent", "both"), "occupied"
                            ),
                            "dark_only": False,
                            "arrive_or_clear": False,
                        }
                    },
                },
            }
        )
        all_lights = sorted({*OVERHEAD, *TASK, *UNCAT})
        self.area = FakeArea(all_lights, feature)
        self.calls: list[tuple[str, str, Any]] = []
        self.unload: list[Any] = []
        self.entry = SimpleNamespace(async_on_unload=self.unload.append)
        self.runtime = AreaLightRuntime(
            commands=AreaCommandTracker(), tracker=LightTracker()
        )
        self.runtime.groups = {
            "overhead_lights": FakeGroup(),
            "task_lights": FakeGroup(),
        }
        self.runtime.all_group = FakeGroup()

        async def handle(call: ServiceCall) -> None:
            self.calls.append((call.service, call.data["entity_id"], call.context))

        hass.services.async_register("light", "turn_on", handle)
        hass.services.async_register("light", "turn_off", handle)

    async def start(self) -> LightCoordinator:
        """Start the Coordinator and return it."""
        await async_setup_coordinator(self.hass, self.entry, self.area, self.runtime)
        await self.hass.async_block_till_done()
        assert isinstance(self.runtime.coordinator, LightCoordinator)
        return self.runtime.coordinator

    async def fire(self, new: list[str], lost: list[str] | None = None) -> None:
        """Send an area state change and wait for it to be handled."""
        async_dispatcher_send(
            self.hass,
            MagicAreasEvents.AREA_STATE_CHANGED,
            AREA_ID,
            (new, lost or []),
        )
        await self.hass.async_block_till_done()

    def services(self) -> dict[str, str]:
        """Return {entity_id: service}, asserting one command per light."""
        result: dict[str, str] = {}
        for service, entity_id, _ctx in self.calls:
            assert entity_id not in result, f"two commands for {entity_id}"
            result[entity_id] = service
        return result


def set_all(hass: HomeAssistant, lights, state: str) -> None:
    """Set all."""
    for light in lights:
        hass.states.async_set(light, state)


@pytest.fixture(name="env")
async def env_fixture(hass: HomeAssistant):
    """Start a Coordinator with Light control on and every light off."""
    env = Env(hass)
    hass.states.async_set(SWITCH_ID, STATE_ON)
    set_all(hass, ["light.o1", "light.o2", "light.t1", *UNCAT], STATE_OFF)
    await env.start()
    yield env
    for stop in env.unload:
        stop()


async def test_facts_from_area() -> None:
    """Presence maps occupied and extended; entity presence comes from the area."""
    area = FakeArea([], {})
    assert facts_from_area(area).presence == Presence.CLEAR
    area.states = [AreaStates.OCCUPIED]
    assert facts_from_area(area).presence == Presence.OCCUPIED
    area.states = [AreaStates.OCCUPIED, AreaStates.EXTENDED, AreaStates.SLEEP]
    area.configured = {AreaStates.SLEEP}
    area.config = {"extended_time": 7}
    facts = facts_from_area(area)
    assert facts.presence == Presence.EXTENDED
    assert facts.sleep and facts.has_sleep_entity
    assert not facts.accent and not facts.has_accent_entity
    assert not facts.has_dark_entity
    assert facts.extended_time == 7


async def test_setup_skips_meta_and_empty_areas(hass: HomeAssistant) -> None:
    """Meta areas and areas without lights get no Coordinator."""
    env = Env(hass)
    env.area._meta = True
    await async_setup_coordinator(hass, env.entry, env.area, env.runtime)
    assert env.runtime.coordinator is None and not env.unload

    env = Env(hass)
    env.area.entities = {"light": []}
    await async_setup_coordinator(hass, env.entry, env.area, env.runtime)
    assert env.runtime.coordinator is None and not env.unload


async def test_no_commands_on_startup(env: Env) -> None:
    """Starting sends nothing, even when the area is occupied."""
    assert env.calls == []
    assert env.runtime.groups["overhead_lights"].reasons["light.o1"].startswith("Off")


async def test_arrival_commands_each_light_once(env: Env) -> None:
    """A light in two categories gets one command, and each has its own context."""
    env.area.states = [AreaStates.OCCUPIED]
    await env.fire([AreaStates.OCCUPIED])
    commands = env.services()
    assert commands["light.o1"] == "turn_on"
    assert commands["light.o2"] == "turn_on"
    assert "light.u1" not in commands
    contexts = {ctx.id for _s, _e, ctx in env.calls}
    assert len(contexts) == len(env.calls)
    for _s, _e, ctx in env.calls:
        assert env.runtime.commands.lookup(ctx, monotonic()).target == STATE_ON
    assert env.runtime.groups["overhead_lights"].reasons["light.o1"].startswith("On")


async def test_manual_light_is_not_commanded(env: Env) -> None:
    """Manual lights get no command and show a manual reason."""
    env.runtime.tracker.mark(["light.o1"], HowManual.OFF)
    env.area.states = [AreaStates.OCCUPIED]
    await env.fire([AreaStates.OCCUPIED])
    assert "light.o1" not in env.services()
    assert (
        env.runtime.groups["overhead_lights"].reasons["light.o1"].startswith("Manual")
    )


async def test_empty_and_foreign_events_are_ignored(env: Env) -> None:
    """Events with no changes, or for another area, do nothing."""
    env.area.states = [AreaStates.OCCUPIED]
    await env.fire([], [])
    async_dispatcher_send(
        env.hass,
        MagicAreasEvents.AREA_STATE_CHANGED,
        "other",
        ([AreaStates.OCCUPIED], []),
    )
    await env.hass.async_block_till_done()
    assert env.calls == []


async def test_clear_resets_manual_then_turns_off(env: Env) -> None:
    """Clearing the room clears manual lights and applies the rules to them."""
    set_all(env.hass, ["light.o1", "light.o2", "light.t1"], STATE_ON)
    env.runtime.tracker.mark(["light.o1"], HowManual.ON)
    env.area.states = [AreaStates.CLEAR]
    await env.fire([AreaStates.CLEAR])
    assert env.runtime.tracker.snapshot() == {}
    assert env.services() == {
        "light.o1": "turn_off",
        "light.o2": "turn_off",
        "light.t1": "turn_off",
    }


async def test_uncategorised_lights_off_when_clear(env: Env) -> None:
    """Uncategorised lights that are on are switched off when the room clears."""
    set_all(env.hass, ["light.u1"], STATE_ON)
    env.area.states = [AreaStates.CLEAR]
    await env.fire([AreaStates.CLEAR])
    assert env.services() == {"light.u1": "turn_off"}
    assert not env.runtime.tracker.is_manual("light.u1")


async def test_uncategorised_lights_untouched_when_setting_off(
    hass: HomeAssistant,
) -> None:
    """With the setting off, uncategorised lights get no command."""
    env = Env(
        hass,
        {
            "overhead_lights": OVERHEAD,
            "light_rules": {"uncategorised_off_when_clear": False},
        },
    )
    hass.states.async_set(SWITCH_ID, STATE_ON)
    set_all(hass, ["light.o1", "light.o2", "light.t1", *UNCAT], STATE_ON)
    await env.start()
    env.area.states = [AreaStates.CLEAR]
    await env.fire([AreaStates.CLEAR])
    assert set(env.services()) == {"light.o1", "light.o2"}


async def test_light_control_off_sends_nothing(env: Env) -> None:
    """While the switch is off nothing is commanded and manual lights stay."""
    env.hass.states.async_set(SWITCH_ID, STATE_OFF)
    await env.hass.async_block_till_done()
    env.runtime.tracker.mark(["light.o1"], HowManual.ON)
    set_all(env.hass, ["light.o2"], STATE_ON)
    env.area.states = [AreaStates.CLEAR]
    await env.fire([AreaStates.CLEAR])
    assert env.calls == []
    assert env.runtime.tracker.is_manual("light.o1")
    assert env.runtime.groups["overhead_lights"].reasons["light.o2"] == (
        "Light control is off"
    )


async def test_switch_turning_on_clears_manual_and_applies(env: Env) -> None:
    """Turning Light control on clears manual lights and applies immediately."""
    env.hass.states.async_set(SWITCH_ID, STATE_OFF)
    await env.hass.async_block_till_done()
    env.runtime.tracker.mark(["light.o1"], HowManual.OFF)
    env.area.states = [AreaStates.OCCUPIED]
    env.hass.states.async_set(SWITCH_ID, STATE_ON)
    await env.hass.async_block_till_done()
    assert env.runtime.tracker.snapshot() == {}
    assert env.services()["light.o1"] == "turn_on"
    assert env.runtime.groups["overhead_lights"].held_calls == 0  # no arrive_or_clear


async def test_unavailable_and_unknown_lights_are_skipped(env: Env) -> None:
    """Lights that cannot be commanded get no call."""
    env.hass.states.async_set("light.o1", STATE_UNAVAILABLE)
    env.hass.states.async_set("light.o2", STATE_UNKNOWN)
    env.area.states = [AreaStates.OCCUPIED]
    await env.fire([AreaStates.OCCUPIED])
    assert set(env.services()) == {"light.t1"}


async def test_tracker_change_publishes_reasons_without_commands(env: Env) -> None:
    """Marking a light updates its reason and sends no command."""
    env.runtime.tracker.mark(["light.o1"], HowManual.MARKED)
    assert (
        env.runtime.groups["overhead_lights"].reasons["light.o1"].startswith("Manual")
    )
    env.runtime.tracker.clear(["light.o1"])
    assert env.runtime.groups["overhead_lights"].reasons["light.o1"].startswith("Off")
    assert env.calls == []


async def test_apply_rules_public(env: Env) -> None:
    """apply_rules commands lights that differ from the rules (used by the switch)."""
    env.area.states = [AreaStates.OCCUPIED]
    env.runtime.coordinator.apply_rules()
    await env.hass.async_block_till_done()
    assert env.services()["light.o1"] == "turn_on"


async def test_property_only_automatic_lights_that_differ(env: Env) -> None:
    """Property 20: one command per non-manual light whose state differs."""
    rng = random.Random(20)
    lights = ["light.o1", "light.o2", "light.t1"]
    for _ in range(40):
        env.calls.clear()
        env.runtime.tracker.clear_all()
        for light in lights:
            env.hass.states.async_set(light, rng.choice([STATE_ON, STATE_OFF]))
        arrive = rng.random() < 0.5
        manual = {light for light in lights if rng.random() < 0.4}
        env.runtime.tracker.mark(manual, HowManual.ON)
        env.area.states = [AreaStates.OCCUPIED] if arrive else [AreaStates.CLEAR]
        await env.fire([AreaStates.OCCUPIED] if arrive else [AreaStates.CLEAR])

        # Arriving: the lights in the default categories turn on; clearing: off
        # and manual lights are reset first.
        target = "turn_on" if arrive else "turn_off"
        wanted_state = STATE_ON if arrive else STATE_OFF
        expected = {
            light: target
            for light in lights
            if env.hass.states.get(light).state != wanted_state
            and (not arrive or light not in manual)
        }
        assert env.services() == expected


async def test_property_uncategorised_only_off_on_clear(env: Env) -> None:
    """Property 21: uncategorised lights change only when the room clears."""
    rng = random.Random(21)
    for _ in range(20):
        env.calls.clear()
        states = {light: rng.choice([STATE_ON, STATE_OFF]) for light in UNCAT}
        for light, state in states.items():
            env.hass.states.async_set(light, state)
        cleared = rng.random() < 0.5
        env.area.states = [AreaStates.CLEAR] if cleared else [AreaStates.OCCUPIED]
        await env.fire([AreaStates.CLEAR] if cleared else [AreaStates.OCCUPIED])
        commanded = {e for _s, e, _c in env.calls if e in UNCAT}
        if cleared:
            assert commanded == {light for light, s in states.items() if s == STATE_ON}
            assert all(s == "turn_off" for s, e, _c in env.calls if e in UNCAT)
        else:
            assert commanded == set()
