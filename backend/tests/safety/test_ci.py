"""The workflow that guards this repository has rules of its own."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def test_workflows_are_least_privilege_and_pinned() -> None:
    assert WORKFLOWS
    for path in WORKFLOWS:
        text = path.read_text(encoding="utf-8")
        workflow = yaml.safe_load(text)
        assert workflow["permissions"] == {"contents": "read"}
        assert set(workflow[True]) <= {"push", "pull_request"}  # YAML reads the key `on` as true
        assert "secrets." not in text and "github.token" not in text
        for job in workflow["jobs"].values():
            assert "permissions" not in job and job["timeout-minutes"] <= 30
            for step in job["steps"]:
                if "uses" in step:
                    assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
                if step.get("uses", "").startswith("actions/checkout@"):
                    assert step["with"]["persist-credentials"] is False
                assert "${{" not in step.get("run", ""), "an expression in a script allows injection"


def test_ci_runs_every_kind_of_check_on_both_systems() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    for name in ("backend", "frontend"):
        systems = " ".join(workflow["jobs"][name]["strategy"]["matrix"]["os"])
        assert "ubuntu" in systems and "windows" in systems
    commands = "\n".join(step.get("run", "") for job in workflow["jobs"].values() for step in job["steps"])
    for needed in (
        "pytest",
        "ruff check",
        "ruff format --check",
        "mypy",
        "oasdiff_crosscheck",
        "typecheck",
        "npm test",
    ):
        assert needed in commands
