"""Machine-readable output. Only the file name is written, never the full path."""

from __future__ import annotations

import json
from dataclasses import asdict, replace

from pcbsense import __version__
from pcbsense.config import Config
from pcbsense.model import Board, CheckResult, Finding


def _check(board: Board, result: CheckResult) -> dict:
    data = asdict(result)
    if board.from_gerber:
        data["findings"] = [asdict(_as_in_gerber(board, finding)) for finding in result.findings]
    return data


def _as_in_gerber(board: Board, finding: Finding) -> Finding:
    """All places the way the Gerber files have them: Y points up."""
    def turned(paths: list[list]) -> list[list]:
        return [[board.shown(*point) for point in path] for path in paths]

    spot = {} if finding.x is None or finding.y is None else dict(
        zip(("x", "y"), board.shown(finding.x, finding.y), strict=True))
    return replace(finding, gap_paths=turned(finding.gap_paths),
                   return_paths=turned(finding.return_paths), **spot)


def to_json(board: Board, results: list[CheckResult], config: Config) -> str:
    data = {
        "schema": 1,
        "tool": {"name": "pcbsense", "version": __version__},
        "board": {
            "file": board.path.name,
            "format_version": board.format_version,
            "generator": board.generator,
            "from_gerber": board.from_gerber,
            "unnamed_nets": sorted(board.unnamed),
            "copper_layers": board.copper_layers,
            "warnings": board.warnings,
        },
        "settings": asdict(config),
        "checks": [_check(board, result) for result in results],
    }
    return json.dumps(data, indent=2, ensure_ascii=False)
