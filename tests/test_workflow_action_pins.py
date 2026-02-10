from __future__ import annotations

from pathlib import Path
import re

PINNED_ACTION_RE = re.compile(
    r"^\s*uses:\s*[^\s@]+/[^\s@]+@(?P<sha>[0-9a-f]{40})(?:\s+#.*)?\s*$"
)
LOCAL_ACTION_RE = re.compile(r"^\s*uses:\s*(\./|docker://)")


def test_workflows_pin_actions_to_shas() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workflows_dir = repo_root / ".github" / "workflows"

    for workflow_path in sorted(workflows_dir.glob("*.yml")):
        for line in workflow_path.read_text(encoding="utf-8").splitlines():
            if "uses:" not in line:
                continue
            if "@" not in line:
                continue
            if LOCAL_ACTION_RE.search(line):
                continue
            assert PINNED_ACTION_RE.match(line), (
                f"{workflow_path.name} uses an unpinned action: {line.strip()}"
            )
