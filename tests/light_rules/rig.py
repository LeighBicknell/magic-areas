"""A real Magic Areas area with mock lights and mock sensors, for integration tests.

The rig sets up the whole integration (presence sensor, light groups, switches,
Coordinator). Presence and the Sleep, Accent and Dark inputs are driven through
the states of mock binary sensors. Nothing is patched.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Context, Event, HomeAssistant, State

from custom_components.magic_areas.const import (
    CONF_ACCENT_ENTITY,
    CONF_DARK_ENTITY,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_FEATURE_MANUAL_OVERRIDE,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
    DATA_LIGHT_RUNTIME,
    DOMAIN,
    MODULE_DATA,
    MagicConfigEntryVersion,
)
from custom_components.magic_areas.light_control.settings import (
    merge_into_feature_config,
)
from custom_components.magic_areas.light_control.types import (
    CategorySettings,
    Choice,
    Situation,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockLight

L1, L2, L3, L4, L5, L6 = (f"light.mock_light_{index}" for index in range(1, 7))
ALL_LIGHTS = (L1, L2, L3, L4, L5, L6)

MOTION = "binary_sensor.motion_sensor"
SLEEP_SENSOR = "binary_sensor.sleep_sensor"
ACCENT_SENSOR = "binary_sensor.accent_sensor"
DARK_SENSOR = "binary_sensor.area_light_sensor"  # on = bright, off = dark

AREA_STATE = f"{BINARY_SENSOR_DOMAIN}.magic_areas_presence_tracking_{DEFAULT_MOCK_AREA}_area_state"
LIGHT_CONTROL = (
    f"{SWITCH_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_light_control"
)
RECORD_SWITCH = f"{SWITCH_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_record_ignored_changes"

OVERHEAD = "overhead_lights"
SLEEP = "sleep_lights"
ACCENT = "accent_lights"
TASK = "task_lights"


def group_id(category: str) -> str:
    """Return the entity id of a Category_Group."""
    return f"{LIGHT_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{category}"


def manual_switch_id(category: str) -> str:
    """Return the entity id of a Manual switch."""
    return f"{SWITCH_DOMAIN}.magic_areas_light_groups_{DEFAULT_MOCK_AREA}_{category}_manual"


def cat(
    category: str,
    lights: Iterable[str],
    *,
    normal: str = "off",
    sleep: str = "off",
    accent: str = "off",
    both: str = "off",
    dark_only: bool = False,
    arrive_or_clear: bool = False,
) -> CategorySettings:
    """Return the settings of a category. Every Choice is Off unless given."""
    return CategorySettings(
        category=category,
        lights=tuple(lights),
        choices={
            Situation.NORMAL: Choice(normal),
            Situation.SLEEP: Choice(sleep),
            Situation.ACCENT: Choice(accent),
            Situation.BOTH: Choice(both),
        },
        dark_only=dark_only,
        arrive_or_clear=arrive_or_clear,
    )


async def settle(hass: HomeAssistant) -> None:
    """Let the presence sensor, the Coordinator and the light services finish."""
    for _ in range(3):
        await hass.async_block_till_done()
        await asyncio.sleep(0)


@dataclass
class Rig:
    """Handles on a running area."""

    hass: HomeAssistant
    entry: MockConfigEntry
    service_calls: list[tuple[str, str, str]] = field(default_factory=list)
    user_contexts: set[str] = field(default_factory=set)

    # Observation

    @property
    def runtime(self) -> Any:
        """Return the light runtime of the area."""
        return self.hass.data[MODULE_DATA][self.entry.entry_id][DATA_LIGHT_RUNTIME]

    @property
    def tracker(self) -> Any:
        """Return the Light_Tracker."""
        return self.runtime.tracker

    @property
    def commands(self) -> list[tuple[str, str]]:
        """Return the (service, light) commands sent by the Coordinator."""
        return [
            (service, entity_id)
            for service, entity_id, context_id in self.service_calls
            if context_id not in self.user_contexts
        ]

    def commands_to(self, light: str) -> list[str]:
        """Return the services sent to one light by the Coordinator."""
        return [service for service, entity_id in self.commands if entity_id == light]

    def clear_commands(self) -> None:
        """Forget the commands seen so far."""
        self.service_calls.clear()

    def state(self, entity_id: str) -> str:
        """Return the state of an entity."""
        state = self.hass.states.get(entity_id)
        assert state is not None, entity_id
        return state.state

    def attributes(self, entity_id: str) -> Mapping[str, Any]:
        """Return the attributes of an entity."""
        state = self.hass.states.get(entity_id)
        assert state is not None, entity_id
        return state.attributes

    def reason(self, light: str, category: str = OVERHEAD) -> str:
        """Return the published Reason of a light, read from a group."""
        return self.attributes(group_id(category))["reasons"][light]

    def is_on(self, light: str) -> bool:
        """Return True if the light is on."""
        return self.state(light) == STATE_ON

    # Inputs

    async def set_sensor(self, entity_id: str, on: bool) -> None:
        """Set a mock binary sensor on or off and let everything settle."""
        old = self.hass.states.get(entity_id)
        self.hass.states.async_set(
            entity_id, STATE_ON if on else STATE_OFF, old.attributes if old else None
        )
        await settle(self.hass)

    async def arrive(self) -> None:
        """Someone enters the room."""
        await self.set_sensor(MOTION, True)
        assert self.state(AREA_STATE) == STATE_ON

    async def leave(self) -> None:
        """Make the room clear."""
        await self.set_sensor(MOTION, False)
        assert self.state(AREA_STATE) == STATE_OFF

    async def user_turn(self, light: str, on: bool) -> None:
        """Switch a light by hand (a service call Magic Areas did not make)."""
        context = Context()
        self.user_contexts.add(context.id)
        await self.hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: light},
            blocking=True,
            context=context,
        )
        await settle(self.hass)

    async def switch(self, entity_id: str, on: bool, context: Context | None = None):
        """Turn a switch on or off through its service."""
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
            context=context,
        )
        await settle(self.hass)

    async def light_control(self, on: bool) -> None:
        """Turn the Light control switch on or off."""
        await self.switch(LIGHT_CONTROL, on)

    async def stop(self) -> None:
        """Unload the integration."""
        await shutdown_integration(self.hass, [self.entry])


async def build_rig(
    hass: HomeAssistant,
    categories: Iterable[CategorySettings] = (),
    *,
    uncategorised_off_when_clear: bool = True,
    secondary_states: bool = False,
    light_control: bool | None = True,
    motion_on: bool = False,
    lights_on: Iterable[str] = (),
    restored: Iterable[State] = (),
    feature_config: dict[str, Any] | None = None,
    entry_version: tuple[int, int] | None = None,
    extra_features: dict[str, Any] | None = None,
    keep_startup_commands: bool = False,
) -> Rig:
    """Set up an area and return a Rig.

    `light_control` True turns the switch on after setup (by its service),
    False leaves it off, None does nothing (use `restored` to set it).
    `feature_config` replaces the generated light_groups config (for old style
    entries). `entry_version` overrides the config entry version.
    """
    on_lights = set(lights_on)
    await setup_mock_entities(
        hass,
        LIGHT_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                MockLight(
                    name=f"mock_light_{index}",
                    state="on" if f"light.mock_light_{index}" in on_lights else "off",
                    unique_id=f"unique_light_{index}",
                )
                for index in range(1, 7)
            ]
        },
    )
    await setup_mock_entities(
        hass,
        BINARY_SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                MockBinarySensor(
                    name="motion_sensor",
                    unique_id="unique_motion",
                    device_class=BinarySensorDeviceClass.MOTION,
                ),
                MockBinarySensor(
                    name="sleep_sensor", unique_id="sleep_sensor", device_class=None
                ),
                MockBinarySensor(
                    name="accent_sensor", unique_id="accent_sensor", device_class=None
                ),
                MockBinarySensor(
                    name="area_light_sensor",
                    unique_id="area_light_sensor",
                    device_class=BinarySensorDeviceClass.LIGHT,
                ),
            ]
        },
    )

    settings = {item.category: item for item in categories}
    if feature_config is None:
        feature_config = merge_into_feature_config(
            {}, settings, uncategorised_off_when_clear
        )
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_LIGHT_GROUPS: feature_config,
        CONF_FEATURE_MANUAL_OVERRIDE: {},
        **(extra_features or {}),
    }
    if secondary_states:
        data[CONF_SECONDARY_STATES] = {
            CONF_SLEEP_ENTITY: SLEEP_SENSOR,
            CONF_ACCENT_ENTITY: ACCENT_SENSOR,
            CONF_DARK_ENTITY: DARK_SENSOR,
        }
    major, minor = entry_version or (
        MagicConfigEntryVersion.MAJOR,
        MagicConfigEntryVersion.MINOR,
    )
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, version=major, minor_version=minor
    )

    if restored:
        mock_restore_cache(hass, list(restored))
    if motion_on:
        # Keep the attributes: the area finds presence sensors by device class
        hass.states.async_set(MOTION, STATE_ON, hass.states.get(MOTION).attributes)

    rig = Rig(hass, entry)

    def _record(event: Event) -> None:
        if event.data.get("domain") != LIGHT_DOMAIN:
            return
        targets = event.data["service_data"].get(ATTR_ENTITY_ID, [])
        if isinstance(targets, str):
            targets = [targets]
        for entity_id in targets:
            rig.service_calls.append(
                (event.data["service"], entity_id, event.context.id)
            )

    hass.bus.async_listen(EVENT_CALL_SERVICE, _record)
    await init_integration(hass, [entry])
    await settle(hass)

    if light_control is not None:
        await rig.light_control(light_control)
    if not keep_startup_commands:
        rig.clear_commands()
    return rig
