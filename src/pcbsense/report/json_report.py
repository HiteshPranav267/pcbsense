"""Machine-readable output. Only the file name is written, never the full path."""

from __future__ import annotations

import json
from dataclasses import asdict

from pcbsense import __version__
from pcbsense.config import Config
from pcbsense.model import Board, CheckResult


def to_json(board: Board, results: list[CheckResult], config: Config) -> str:
    data = {
        "schema": 1,
        "tool": {"name": "pcbsense", "version": __version__},
        "board": {
            "file": board.path.name,
            "format_version": board.format_version,
            "generator": board.generator,
            "copper_layers": board.copper_layers,
            "warnings": board.warnings,
        },
        "settings": asdict(config),
        "checks": [asdict(result) for result in results],
    }
    return json.dumps(data, indent=2, ensure_ascii=False)
