from pathlib import Path

import pytest

from pcbsense.checks import run_checks
from pcbsense.config import Config, PowerConfig, RailConfig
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


@pytest.fixture
def check_power(board_path):
    """The power check alone. `loads` is the current of each part in amps."""
    def run(name: str, loads: dict[str, float], source: str = "J1", **settings) -> CheckResult:
        rail = RailConfig(source, loads, settings.pop("volts", None))
        config = Config(power=PowerConfig(rails={"+5V": rail}, **settings))
        return run_checks(load_board(board_path(name)), config)[1]

    return run
