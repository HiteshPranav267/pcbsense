from pathlib import Path

import pytest

from pcbsense.checks import run_checks
from pcbsense.config import Config
from pcbsense.model import CheckResult
from pcbsense.parser import load_board

BOARDS = Path(__file__).parent / "boards"


@pytest.fixture
def board_path():
    return lambda name: BOARDS / f"{name}.kicad_pcb"


@pytest.fixture
def check(board_path):
    def run(name: str, config: Config | None = None) -> CheckResult:
        return run_checks(load_board(board_path(name)), config or Config())[0]

    return run
