"""The conversion tables in docs/source/features/light-groups.md match convert_category.

The tables are parsed from the markdown, so a change to the docs or to the
conversion that makes them disagree fails here (Requirements 23.4 to 23.6).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.magic_areas.const import (
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    LIGHT_GROUP_ACT_ON_STATE_CHANGE,
)
from custom_components.magic_areas.light_control.conversion import convert_category
from custom_components.magic_areas.light_control.types import Choice, Situation

DOC = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "source"
    / "features"
    / "light-groups.md"
)

DEFAULT_ACT_ON = [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE, LIGHT_GROUP_ACT_ON_STATE_CHANGE]

SITUATION_BY_LABEL = {
    "Normally": Situation.NORMAL,
    "While Sleep is on": Situation.SLEEP,
    "While Accent is on": Situation.ACCENT,
    "While Sleep and Accent are both on": Situation.BOTH,
}
CHOICE_BY_LABEL = {
    "Off": Choice.OFF,
    "On while occupied": Choice.OCCUPIED,
    "On once occupied for N min": Choice.EXTENDED,
    "On, even when the room is clear": Choice.ALWAYS,
}


def _table_after(heading: str) -> list[tuple[str, str]]:
    """Return the (left, right) cells of the first table after a bold heading."""
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(heading))
    rows: list[tuple[str, str]] = []
    in_table = False
    for line in lines[start + 1 :]:
        if line.startswith("|"):
            in_table = True
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if set(cells[0]) <= set("-: "):
                continue
            rows.append((cells[0], cells[1]))
        elif in_table:
            break
    return rows[1:]  # drop the header row


def _strip(text: str) -> str:
    return text.replace("**", "").replace("`", "").strip()


def _states_for(condition: str) -> list[list[str]]:
    """Return old state lists that satisfy a documented condition."""
    text = _strip(condition)
    table = {
        "contains occupied": [["occupied"]],
        "has no occupied but contains extended": [["extended"]],
        "has neither": [[]],
        "contains sleep": [["sleep"]],
        "does not contain sleep": [[]],
        "contains accented": [["accented"]],
        "does not contain accented": [[]],
        "contains sleep or accented": [["sleep"], ["accented"], ["sleep", "accented"]],
        "contains neither sleep nor accented": [[]],
        "is empty": [[]],
    }
    return table[text]


def _expected(result: str) -> tuple[Situation | None, Choice]:
    """Parse "Normally: On while occupied" or "All four dropdowns: Off"."""
    label, choice_label = (_strip(part) for part in result.split(":", 1))
    if label == "All four dropdowns":
        return None, CHOICE_BY_LABEL[choice_label]
    return SITUATION_BY_LABEL[label], CHOICE_BY_LABEL[choice_label]


def test_step_1_table_matches_convert_category() -> None:
    """Every row of the dropdown table equals the converted choices."""
    rows = _table_after("**Step 1")
    assert len(rows) == 10
    for condition, result in rows:
        situation, choice = _expected(result)
        for states in _states_for(condition):
            converted = convert_category(states, DEFAULT_ACT_ON)
            if situation is None:
                assert all(c == choice for c in converted.choices.values()), condition
            else:
                assert converted.choices[situation] == choice, (condition, states)


ACT_ON_BY_LABEL = {
    "Occupancy and state (the default)": DEFAULT_ACT_ON,
    "Occupancy only": [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
    "State only": [LIGHT_GROUP_ACT_ON_STATE_CHANGE],
    "Neither": [],
}


def test_step_2_table_matches_convert_category() -> None:
    """Every row of the "act on" table equals the converted flags."""
    rows = _table_after("**Step 2")
    assert len(rows) == 4
    for label, result in rows:
        converted = convert_category(
            ["occupied", "sleep"], ACT_ON_BY_LABEL[_strip(label)]
        )
        text = _strip(result)
        if text.startswith("All four dropdowns Off"):
            assert all(c == Choice.OFF for c in converted.choices.values()), label
            assert not converted.arrive_or_clear and not converted.state_only_notice
            continue
        ticked = "not ticked" not in text
        assert converted.arrive_or_clear is ticked, label
        assert converted.state_only_notice is ("notice" in text), label


def test_step_3_dark_only_is_ticked_for_every_category() -> None:
    """The documented "Only on when it's dark" conversion is always ticked."""
    rows = dict(_table_after("**Step 3"))
    assert _strip(rows["Only on when it's dark"]).startswith(
        "Ticked for every category"
    )
    for act_on in ACT_ON_BY_LABEL.values():
        for states in ([], ["occupied"], ["extended", "sleep", "accented"]):
            assert convert_category(states, act_on).dark_only is True


@pytest.mark.parametrize("minutes", [1, 5, 30])
def test_worked_example_matches_convert_category(minutes: int) -> None:
    """The worked example (extended + sleep, default act on) is what the code gives."""
    converted = convert_category(["extended", "sleep"], DEFAULT_ACT_ON, minutes)
    assert converted.choices == {
        Situation.NORMAL: Choice.EXTENDED,
        Situation.SLEEP: Choice.OCCUPIED,
        Situation.ACCENT: Choice.OFF,
        Situation.BOTH: Choice.OCCUPIED,
    }
    assert converted.dark_only is True
    assert converted.arrive_or_clear is False
    text = DOC.read_text(encoding="utf-8")
    assert "Normally: **On once occupied for 5 min**" in text
