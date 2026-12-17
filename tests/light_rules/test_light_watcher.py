"""Tests for the light rules change watcher."""

# pylint: disable=protected-access,use-implicit-booleaness-not-comparison

from __future__ import annotations

import contextlib
from datetime import timedelta
import random
from time import monotonic
from types import SimpleNamespace

import pytest

from homeassistant.const import (
    EVENT_STATE_CHANGED,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, Event, HomeAssistant, State
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from custom_components.magic_areas.const import SIGNAL_LIGHT_GROUP_CHANGE, ChangeKind
from custom_components.magic_areas.light_control.commands import (
    AreaCommandTracker,
    GroupChange,
)
from custom_components.magic_areas.light_control.tracker import LightTracker
from custom_components.magic_areas.light_control.types import HowManual
from custom_components.magic_areas.light_control.watcher import LightChangeWatcher

SLUG = "kitchen"
SWITCH_ID = f"switch.magic_areas_light_groups_{SLUG}_light_control"
LIGHT_A = "light.a"
LIGHT_B = "light.b"
LIGHT_C = "light.c"  # in two categories
LIGHT_U = "light.uncategorised"
GROUP_OVERHEAD = "light.magic_areas_light_groups_kitchen_overhead_lights"
GROUP_TASK = "light.magic_areas_light_groups_kitchen_task_lights"


class Env:
    """A watcher with a real tracker and command tracker, and recorded notices."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Create the watcher and record its notices."""
        self.hass = hass
        self.tracker = LightTracker()
        self.commands = AreaCommandTracker()
        self.notices: dict[str, list[GroupChange]] = {
            GROUP_OVERHEAD: [],
            GROUP_TASK: [],
        }
        for group_id, store in self.notices.items():
            async_dispatcher_connect(
                hass, SIGNAL_LIGHT_GROUP_CHANGE.format(group_id), store.append
            )
        self.watcher = LightChangeWatcher(
            hass,
            SimpleNamespace(slug=SLUG),
            self.tracker,
            self.commands,
            categories={
                "overhead_lights": [LIGHT_A, LIGHT_C],
                "task_lights": [LIGHT_B, LIGHT_C],
            },
            group_entity_ids={
                "overhead_lights": GROUP_OVERHEAD,
                "task_lights": GROUP_TASK,
            },
        )
        self.stop = self.watcher.async_start()

    async def set_state(
        self, entity_id: str, state: str, context: Context | None = None, **attrs
    ) -> Context:
        """Set a light state with a context the command tracker may not know."""
        context = context or Context()
        self.hass.states.async_set(entity_id, state, attrs, context=context)
        await self.hass.async_block_till_done()
        return context


@pytest.fixture(name="env")
async def env_fixture(hass: HomeAssistant):
    """Return a started watcher with Light control on and all lights off."""
    hass.states.async_set(SWITCH_ID, STATE_ON)
    for light in (LIGHT_A, LIGHT_B, LIGHT_C, LIGHT_U):
        hass.states.async_set(light, STATE_OFF)
    await hass.async_block_till_done()
    env = Env(hass)
    yield env
    with contextlib.suppress(ValueError):  # a test may have stopped it already
        env.stop()


def all_notices(env: Env) -> list[GroupChange]:
    """All notices."""
    return [n for store in env.notices.values() for n in store]


async def test_manual_change_marks_light_and_notifies_group(env: Env) -> None:
    """Manual change marks light and notifies group."""
    context = await env.set_state(LIGHT_A, STATE_ON)

    record = env.tracker.get(LIGHT_A)
    assert record is not None and record.how == HowManual.ON
    assert record.since == env.hass.states.get(LIGHT_A).last_updated
    notices = env.notices[GROUP_OVERHEAD]
    assert [(n.kind, n.old_state, n.new_state) for n in notices] == [
        (ChangeKind.MANUAL, STATE_OFF, STATE_ON)
    ]
    assert notices[0].context == context
    assert env.notices[GROUP_TASK] == []


async def test_manual_off_is_recorded_as_off(env: Env) -> None:
    """Manual off is recorded as off."""
    await env.set_state(LIGHT_A, STATE_ON)
    env.tracker.clear_all()
    await env.set_state(LIGHT_A, STATE_OFF)
    assert env.tracker.get(LIGHT_A).how == HowManual.OFF


async def test_own_command_echo_is_not_manual(env: Env) -> None:
    """Own command echo is not manual."""
    context = Context()
    env.commands.register(context, STATE_ON, monotonic())

    await env.set_state(LIGHT_A, STATE_ON, context)

    assert not env.tracker.is_manual(LIGHT_A)
    assert all_notices(env) == []


async def test_own_command_is_settled_so_later_change_is_manual(env: Env) -> None:
    """Own command is settled so later change is manual."""
    context = Context()
    env.commands.register(context, STATE_ON, monotonic())
    await env.set_state(LIGHT_A, STATE_ON, context)

    command = env.commands.lookup(context, monotonic())
    assert command is not None
    assert command.expires_at <= monotonic() + 1.0  # shortened by settle

    command.expires_at = 0  # grace over
    await env.set_state(LIGHT_A, STATE_OFF, context)
    assert env.tracker.is_manual(LIGHT_A)


async def test_pending_command_with_other_state_is_not_manual(env: Env) -> None:
    """A change that does not reach the commanded state yet is left alone."""
    context = Context()
    env.commands.register(context, STATE_ON, monotonic())
    await env.set_state(LIGHT_A, STATE_ON)  # manual on, unrelated context
    env.tracker.clear_all()
    env.notices[GROUP_OVERHEAD].clear()

    await env.set_state(LIGHT_A, STATE_OFF, context)  # command wants on

    assert not env.tracker.is_manual(LIGHT_A)
    assert all_notices(env) == []


async def test_child_context_matches_parent_command(env: Env) -> None:
    """Child context matches parent command."""
    parent = Context()
    env.commands.register(parent, STATE_ON, monotonic())

    await env.set_state(LIGHT_A, STATE_ON, Context(parent_id=parent.id))

    assert not env.tracker.is_manual(LIGHT_A)


async def test_manual_change_while_presence_clear_is_marked(env: Env) -> None:
    """The watcher does not look at Presence (Requirement 13.4)."""
    area = SimpleNamespace(slug=SLUG, is_occupied=lambda: False)
    env.watcher.area = area
    await env.set_state(LIGHT_B, STATE_ON)
    assert env.tracker.is_manual(LIGHT_B)


@pytest.mark.parametrize("ignored_state", [STATE_UNAVAILABLE, STATE_UNKNOWN])
async def test_unavailable_round_trip_is_ignored(env: Env, ignored_state: str) -> None:
    """Unavailable round trip is ignored."""
    await env.set_state(LIGHT_A, ignored_state)
    await env.set_state(LIGHT_A, STATE_OFF)

    assert not env.tracker.is_manual(LIGHT_A)
    kinds = [(n.kind, n.old_state, n.new_state) for n in env.notices[GROUP_OVERHEAD]]
    assert kinds == [
        (ChangeKind.IGNORED, STATE_OFF, ignored_state),
        (ChangeKind.IGNORED, ignored_state, STATE_OFF),
    ]


async def test_brightness_only_change_is_ignored(env: Env) -> None:
    """Brightness only change is ignored."""
    await env.set_state(LIGHT_A, STATE_ON, brightness=10)
    env.tracker.clear_all()
    env.notices[GROUP_OVERHEAD].clear()

    await env.set_state(LIGHT_A, STATE_ON, brightness=200)

    assert not env.tracker.is_manual(LIGHT_A)
    notices = env.notices[GROUP_OVERHEAD]
    assert [n.kind for n in notices] == [ChangeKind.IGNORED]
    # Stamped with the update time, not the last on/off flip.
    state = env.hass.states.get(LIGHT_A)
    assert notices[0].time == state.last_updated
    assert state.last_updated > state.last_changed


async def test_ignored_notices_do_not_touch_tracker(env: Env) -> None:
    """Ignored notices do not touch tracker."""
    await env.set_state(LIGHT_A, STATE_ON)
    before = env.tracker.snapshot()

    await env.set_state(LIGHT_A, STATE_UNAVAILABLE)
    await env.set_state(LIGHT_A, STATE_ON)

    assert env.tracker.snapshot() == before


async def test_light_control_off_records_and_sends_nothing(env: Env) -> None:
    """Light control off records and sends nothing."""
    env.hass.states.async_set(SWITCH_ID, STATE_OFF)
    await env.hass.async_block_till_done()

    await env.set_state(LIGHT_A, STATE_ON)
    await env.set_state(LIGHT_A, STATE_UNAVAILABLE)

    assert env.tracker.snapshot() == {}
    assert all_notices(env) == []


async def test_missing_light_control_switch_counts_as_off(env: Env) -> None:
    """Missing light control switch counts as off."""
    env.hass.states.async_remove(SWITCH_ID)
    await env.set_state(LIGHT_A, STATE_ON)
    assert env.tracker.snapshot() == {}


async def test_shared_light_notifies_both_groups(env: Env) -> None:
    """Shared light notifies both groups."""
    await env.set_state(LIGHT_C, STATE_ON)

    assert env.tracker.is_manual(LIGHT_C)
    for group_id in (GROUP_OVERHEAD, GROUP_TASK):
        assert [n.kind for n in env.notices[group_id]] == [ChangeKind.MANUAL]
    # One record, one mark.
    assert set(env.tracker.snapshot()) == {LIGHT_C}


async def test_shared_light_ignored_change_notifies_both_groups(env: Env) -> None:
    """Shared light ignored change notifies both groups."""
    await env.set_state(LIGHT_C, STATE_UNAVAILABLE)
    for group_id in (GROUP_OVERHEAD, GROUP_TASK):
        assert [n.kind for n in env.notices[group_id]] == [ChangeKind.IGNORED]


async def test_uncategorised_light_is_not_tracked(env: Env) -> None:
    """Uncategorised light is not tracked."""
    seen: list[Event] = []
    env.hass.bus.async_listen(EVENT_STATE_CHANGED, seen.append)
    handled: list[Event] = []
    env.watcher._handle_event = handled.append  # noqa: SLF001
    env.stop()
    env.stop = env.watcher.async_start()  # re-subscribe with the replaced handler

    await env.set_state(LIGHT_U, STATE_ON)
    assert handled == []
    assert env.tracker.snapshot() == {}
    assert all_notices(env) == []

    await env.set_state(LIGHT_A, STATE_ON)
    assert len(handled) == 1


async def test_stop_removes_listeners(env: Env) -> None:
    """Stop removes listeners."""
    env.stop()
    await env.set_state(LIGHT_A, STATE_ON)
    assert env.tracker.snapshot() == {}
    assert all_notices(env) == []


async def test_no_lights_gives_noop_unsubscribe(hass: HomeAssistant) -> None:
    """No lights gives noop unsubscribe."""
    watcher = LightChangeWatcher(
        hass,
        SimpleNamespace(slug=SLUG),
        LightTracker(),
        AreaCommandTracker(),
        categories={},
        group_entity_ids={},
    )
    watcher.async_start()()


async def test_restored_old_state_is_ignored(env: Env) -> None:
    """Restored old state is ignored."""
    await env.set_state(LIGHT_A, STATE_OFF, restored=True)
    env.notices[GROUP_OVERHEAD].clear()
    await env.set_state(LIGHT_A, STATE_ON)
    assert not env.tracker.is_manual(LIGHT_A)


# Feature: magic-areas-light-rules, Property 15: Light change classification

PROPERTY_SEED = 20261215
STATES = (STATE_ON, STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN)
COMMANDS = (None, "registered")  # a command for the event's context, or none


def _expected(old: str, new: str, restored: bool, command: str | None, target: str):
    """Independent model of the classification: 'manual', 'own', 'pending', 'ignored'."""
    if old not in (STATE_ON, STATE_OFF) or new not in (STATE_ON, STATE_OFF):
        return "ignored"
    if old == new or restored:
        return "ignored"
    if command is None:
        return "manual"
    return "own" if new == target else "pending"


def _cases(count: int):
    rng = random.Random(PROPERTY_SEED)
    return [
        (
            rng.choice(STATES),
            rng.choice(STATES),
            rng.random() < 0.15,
            rng.choice(COMMANDS),
            rng.choice((STATE_ON, STATE_OFF)),
            rng.random() < 0.8,
        )
        for _ in range(count)
    ]


@pytest.mark.parametrize(
    ("old", "new", "restored", "command", "target", "light_control"),
    _cases(200),
    ids=[f"seed{PROPERTY_SEED}-{i}" for i in range(200)],
)
# pylint: disable-next=too-many-positional-arguments
async def test_property_light_change_classification(
    hass: HomeAssistant, old, new, restored, command, target, light_control
) -> None:
    """Validates: Requirements 13.1 to 13.5, 13.6."""
    hass.states.async_set(SWITCH_ID, STATE_ON if light_control else STATE_OFF)
    env = Env(hass)
    context = Context()
    if command is not None:
        env.commands.register(context, target, monotonic())
    now = dt_util.utcnow()
    old_state = State(
        LIGHT_A,
        old,
        {"restored": True} if restored else {},
        last_updated=now - timedelta(minutes=1),
    )
    new_state = State(LIGHT_A, new, {}, last_updated=now)
    event = Event(
        EVENT_STATE_CHANGED,
        {"entity_id": LIGHT_A, "old_state": old_state, "new_state": new_state},
        context=context if command is not None else Context(),
    )

    env.watcher._handle_event(event)  # noqa: SLF001
    await hass.async_block_till_done()

    expected = _expected(old, new, restored, command, target)
    notices = env.notices[GROUP_OVERHEAD]
    if not light_control:
        assert env.tracker.snapshot() == {}
        assert all_notices(env) == []
    elif expected == "manual":
        assert env.tracker.get(LIGHT_A).how == HowManual(new)
        assert [n.kind for n in notices] == [ChangeKind.MANUAL]
    elif expected == "ignored":
        assert env.tracker.snapshot() == {}
        assert [n.kind for n in notices] == [ChangeKind.IGNORED]
    else:
        assert env.tracker.snapshot() == {}
        assert notices == []
    env.stop()
