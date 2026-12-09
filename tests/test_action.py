"""Checks on action.yml: runners refuse an action whose metadata is not valid YAML, before any step runs."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def action() -> dict[str, Any]:
    loaded = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_action_is_a_composite_running_sync(action: dict[str, Any]) -> None:
    steps = action["runs"]["steps"]
    assert action["runs"]["using"] == "composite"
    assert len(steps) == 1
    assert steps[0]["run"] == 'bash "${{ github.action_path }}/sync.sh"'
    assert steps[0]["env"]["ACTION_PATH"] == "${{ github.action_path }}"


def test_every_input_reaches_sync_sh(action: dict[str, Any]) -> None:
    env = action["runs"]["steps"][0]["env"]
    script = (ROOT / "sync.sh").read_text(encoding="utf-8")
    for name, spec in action["inputs"].items():
        var = "INPUT_" + name.upper().replace("-", "_")
        assert isinstance(spec["description"], str), name
        assert env[var] == f"${{{{ inputs.{name} }}}}", name
        assert re.search(rf"\b{var}\b", script), f"sync.sh never reads {var}"
    assert {k for k in env if k.startswith("INPUT_")} == {
        "INPUT_" + n.upper().replace("-", "_") for n in action["inputs"]
    }


def test_readme_documents_every_input(action: dict[str, Any]) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\| `([a-z-]+)` \|", readme, flags=re.MULTILINE))
    assert documented == set(action["inputs"])
