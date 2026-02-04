from __future__ import annotations

from pathlib import Path


def _block_contains(block: list[str], needle: str) -> bool:
    return any(needle in line for line in block)


def test_dependabot_updates_github_actions() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    dependabot_path = repo_root / ".github" / "dependabot.yml"
    content = dependabot_path.read_text(encoding="utf-8")

    blocks: list[list[str]] = []
    current: list[str] = []
    for line in content.splitlines():
        if line.lstrip().startswith("- package-ecosystem:"):
            if current:
                blocks.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append(current)

    github_actions_block: list[str] | None = None
    for block in blocks:
        if _block_contains(block, "package-ecosystem: \"github-actions\"") or _block_contains(
            block, "package-ecosystem: 'github-actions'"
        ) or _block_contains(block, "package-ecosystem: github-actions"):
            github_actions_block = block
            break

    assert github_actions_block is not None, (
        "Dependabot must include a github-actions update entry to keep pinned SHAs current."
    )
    assert _block_contains(github_actions_block, "directory: \"/\"") or _block_contains(
        github_actions_block, "directory: '/'"
    ) or _block_contains(github_actions_block, "directory: /")
    assert _block_contains(github_actions_block, "interval: \"weekly\"") or _block_contains(
        github_actions_block, "interval: 'weekly'"
    ) or _block_contains(github_actions_block, "interval: weekly")
