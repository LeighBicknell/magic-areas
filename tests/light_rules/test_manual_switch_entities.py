"""Entity-level tests of the Manual and Record ignored changes switches.

These run on a real area. They cover what the old `test_light_manual_switch.py`
checked and the light rules tests did not: ignored change recording, entity
categories, unchanged Light Control switch ids, and the Record switch defaults.
"""

# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

import asyncio

import pytest

from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import EVENT_STATE_CHANGED, STATE_OFF, STATE_ON
from homeassistant.core import Context, Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.magic_areas.const import ChangeOrigin

from tests.const import DEFAULT_MOCK_AREA
from tests.light_rules.rig import (
    L1,
    LIGHT_CONTROL,
    OVERHEAD,
    RECORD_SWITCH,
    Rig,
    build_rig,
    cat,
    group_id,
    manual_switch_id,
    settle,
)


async def make_rig(hass: HomeAssistant) -> Rig:
    """Return an area with one overhead light and the Manual switches."""
    return await build_rig(hass, [cat(OVERHEAD, [L1], normal="occupied")])


def records(rig: Rig) -> dict:
    """Return only the two record attributes of the Manual switch."""
    return {
        key: value
        for key, value in rig.attributes(manual_switch_id(OVERHEAD)).items()
        if key in ("last_manual_change", "last_ignored_change")
    }


async def light_change(
    rig: Rig, state: str, user_id: str | None = None, **attributes
) -> Context:
    """Change the light state with a context Magic Areas did not make."""
    context = Context(user_id=user_id)
    old = rig.hass.states.get(L1)
    rig.hass.states.async_set(
        L1, state, {**(old.attributes if old else {}), **attributes}, context=context
    )
    await settle(rig.hass)
    return context


@pytest.mark.parametrize("ignored_state", ["unavailable", "unknown"])
async def test_ignored_change_recording_on_and_off(
    hass: HomeAssistant, hass_admin_user, ignored_state: str
) -> None:
    """The Record switch decides whether ignored changes are written.

    With recording off an ignored change writes nothing to the Manual switch.
    With it on the change is recorded and replaced by the next one. Turning
    it off removes the record. Ignored changes never touch the Manual state or
    `last_manual_change`.
    """
    rig = await make_rig(hass)
    switch_id = manual_switch_id(OVERHEAD)
    writes: list[Event] = []
    hass.bus.async_listen(
        EVENT_STATE_CHANGED,
        lambda event: (
            writes.append(event) if event.data["entity_id"] == switch_id else None
        ),
    )
    await light_change(rig, "on")  # a manual change, to have a record
    manual = records(rig)["last_manual_change"]
    assert rig.state(switch_id) == STATE_ON
    writes.clear()

    # Recording off: an unavailable-and-back cycle is two ignored changes
    await light_change(rig, ignored_state)
    await light_change(rig, "off")
    assert writes == []
    assert "last_ignored_change" not in rig.attributes(switch_id)
    assert records(rig) == {"last_manual_change": manual}
    assert rig.state(switch_id) == STATE_ON

    # Recording on
    await rig.switch(RECORD_SWITCH, True)
    first = await light_change(rig, ignored_state, hass_admin_user.id)
    ignored = records(rig)["last_ignored_change"]
    assert ignored["context_id"] == first.id
    assert ignored["old_state"] == "off"
    assert ignored["new_state"] == ignored_state
    assert ignored["origin"] == ChangeOrigin.USER
    assert ignored["user_name"] == hass_admin_user.name

    second = await light_change(rig, "off")
    ignored = records(rig)["last_ignored_change"]
    assert ignored["context_id"] == second.id
    assert ignored["old_state"] == ignored_state
    assert ignored["origin"] == ChangeOrigin.OTHER
    assert records(rig)["last_manual_change"] == manual
    assert rig.state(switch_id) == STATE_ON

    # Recording off again removes the record and nothing else
    await rig.switch(RECORD_SWITCH, False)
    assert records(rig) == {"last_manual_change": manual}
    assert rig.state(switch_id) == STATE_ON
    await rig.stop()


async def test_ignored_attribute_update_uses_last_updated(hass: HomeAssistant) -> None:
    """An ignored attribute-only update is stamped with `last_updated`.

    An on to on update (such as an Adaptive Lighting brightness change) is
    stamped with when the update happened, not when the light last switched
    (`last_changed`, which an attribute-only update leaves alone).
    """
    rig = await make_rig(hass)
    await rig.switch(RECORD_SWITCH, True)
    await light_change(rig, "on")  # real change: last_changed == last_updated
    manual = records(rig)["last_manual_change"]
    before = hass.states.get(L1)
    switched_at = dt_util.as_local(before.last_changed)
    assert manual["timestamp"] == switched_at.isoformat()

    await asyncio.sleep(0.01)  # real clock: HA stamps states with the wall time
    await light_change(rig, "on", brightness=77)

    after = hass.states.get(L1)
    assert after.last_updated > before.last_updated
    assert after.last_changed == before.last_changed  # attribute-only
    ignored = records(rig)["last_ignored_change"]
    assert ignored["timestamp"] == dt_util.as_local(after.last_updated).isoformat()
    assert ignored["timestamp"] != switched_at.isoformat()
    assert records(rig)["last_manual_change"] == manual
    await rig.stop()


async def test_entity_category(hass: HomeAssistant) -> None:
    """The Manual switch has no entity category, the Record switch has config."""
    rig = await make_rig(hass)
    registry = er.async_get(hass)
    assert registry.async_get(manual_switch_id(OVERHEAD)).entity_category is None
    assert registry.async_get(RECORD_SWITCH).entity_category == er.EntityCategory.CONFIG
    await rig.stop()


async def test_light_control_switch_unchanged(hass: HomeAssistant) -> None:
    """The Light Control switch and the group keep their ids, name and category.

    The Manual and Record switches share the Light Control switch's Area device.
    """
    rig = await build_rig(
        hass, [cat(OVERHEAD, [L1], normal="occupied")], light_control=None
    )
    registry = er.async_get(hass)
    entry = registry.async_get(LIGHT_CONTROL)
    assert entry is not None
    assert entry.unique_id == (
        f"magic_areas_light_groups_switch_{DEFAULT_MOCK_AREA}_light_control"
    )
    assert entry.translation_key == "light_control"
    assert entry.entity_category == er.EntityCategory.CONFIG
    assert entry.original_name == "Light Control"
    assert rig.state(LIGHT_CONTROL) == STATE_OFF  # default state

    for entity_id in (manual_switch_id(OVERHEAD), RECORD_SWITCH):
        assert registry.async_get(entity_id).device_id == entry.device_id

    group_entry = registry.async_get(group_id(OVERHEAD))
    assert group_entry.unique_id == (
        f"magic_areas_light_groups_light_{DEFAULT_MOCK_AREA}_{OVERHEAD}"
    )
    assert group_entry.device_id == entry.device_id
    await rig.stop()


async def test_record_switch_created_default_off(hass: HomeAssistant) -> None:
    """Exactly one Record ignored changes switch exists, off by default."""
    rig = await make_rig(hass)
    registry = er.async_get(hass)
    entry = registry.async_get(RECORD_SWITCH)
    assert entry is not None
    assert entry.unique_id == (
        f"magic_areas_light_groups_switch_{DEFAULT_MOCK_AREA}_record_ignored_changes"
    )
    assert entry.original_name == "Record ignored changes"
    assert rig.state(RECORD_SWITCH) == STATE_OFF

    record_switches = [
        e
        for e in registry.entities.values()
        if e.domain == SWITCH_DOMAIN and e.entity_id.endswith("_record_ignored_changes")
    ]
    assert len(record_switches) == 1
    assert "last_ignored_change" not in rig.attributes(manual_switch_id(OVERHEAD))
    await rig.stop()
