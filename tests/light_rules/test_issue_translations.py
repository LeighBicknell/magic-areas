"""Check the Repairs notice translation for the light rules upgrade."""

import json
from pathlib import Path

from custom_components.magic_areas.const import ISSUE_LIGHT_RULES_STATE_ONLY

EN_JSON = (
    Path(__file__).parents[2]
    / "custom_components"
    / "magic_areas"
    / "translations"
    / "en.json"
)


def _issue() -> dict:
    data = json.loads(EN_JSON.read_text(encoding="utf-8"))
    return data["issues"][ISSUE_LIGHT_RULES_STATE_ONLY]


def test_issue_translation_exists() -> None:
    """The notice has a title and a description."""
    issue = _issue()
    assert issue["title"]
    assert issue["description"]


def test_issue_translation_uses_both_placeholders() -> None:
    """Title and description mention the area and the category as needed."""
    issue = _issue()
    assert "{area}" in issue["title"]
    assert "{category}" in issue["title"]
    assert "{area}" in issue["description"]
