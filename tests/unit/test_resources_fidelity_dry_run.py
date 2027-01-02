"""Every shipped ``*.oct.md`` resource passes ``octave_write``'s fidelity rule in a content-mode dry run.

Records: OCTAVE-MCP-DIRECTION-RULINGS-AMENDMENT-20261117 (WRITE_RULE: refuse writes that drop or alter
content). A shipped resource that the tool would refuse cannot be maintained through the tool, so each one
must round-trip with ``status == "success"``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from octave_mcp.mcp.write import WriteTool

REPO_ROOT = Path(__file__).resolve().parents[2]
RESOURCES = REPO_ROOT / "src" / "octave_mcp" / "resources"
RESOURCE_FILES = sorted(RESOURCES.rglob("*.oct.md"))


def test_resource_corpus_is_not_vacuous() -> None:
    assert len(RESOURCE_FILES) >= 31, len(RESOURCE_FILES)


@pytest.mark.parametrize("path", RESOURCE_FILES, ids=lambda path: path.relative_to(RESOURCES).as_posix())
def test_resource_dry_run_write_succeeds(path: Path) -> None:
    result = asyncio.run(
        WriteTool().execute(target_path=str(path), content=path.read_text(encoding="utf-8"), dry_run=True)
    )
    assert result.get("status") == "success", (
        result.get("fidelity_violation_counts"),
        result.get("fidelity_violations"),
        result.get("errors"),
    )
