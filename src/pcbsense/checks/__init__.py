"""Checks. Each one takes a Board and a Config and returns a CheckResult."""

from pcbsense.checks.decoupling import check_decoupling
from pcbsense.checks.ground_gap import check_ground_gaps
from pcbsense.checks.power import check_power
from pcbsense.config import Config
from pcbsense.model import Board, CheckResult

ALL_CHECKS = [check_ground_gaps, check_power, check_decoupling]


def run_checks(board: Board, config: Config) -> list[CheckResult]:
    results = []
    for check in ALL_CHECKS:
        result = check(board, config)
        kept = [f for f in result.findings if f.rule_id not in config.rules.mute]
        result.muted = len(result.findings) - len(kept)
        result.findings = sorted(
            kept, key=lambda f: (-f.severity.rank, f.confidence != "high", f.confidence == "low")
        )
        results.append(result)
    return results
