"""Builds the bring-up checklist: what to do at the bench when the board arrives."""

from __future__ import annotations

from dataclasses import dataclass, field

from pcbsense.checks.power_text import drop_range
from pcbsense.config import Config
from pcbsense.model import Board, CheckResult, CheckStatus, Severity
from pcbsense.nets import display_name, is_ground, is_power

MOST_RAILS = 10


@dataclass
class Section:
    title: str
    items: list[str] = field(default_factory=list)


def power_rails(board: Board, config: Config) -> list[str]:
    """Power nets that reach at least two pads, most-used first."""
    counts: dict[str, int] = {}
    for pad in board.pads:
        if pad.net and is_power(pad.net, config.nets):
            counts[pad.net] = counts.get(pad.net, 0) + 1
    return sorted((n for n, c in counts.items() if c >= 2), key=lambda n: -counts[n])


def build_checklist(board: Board, results: list[CheckResult], config: Config) -> list[Section]:
    rails = power_rails(board, config)
    shown = rails[:MOST_RAILS]
    ground = next((n for n in board.nets if is_ground(n, config.nets)), "ground")

    before = Section("Before power", [
        "Look over the board under good light. Check for solder bridges, missing parts, and "
        "chips or diodes fitted the wrong way round.",
    ])
    before.items += [
        f"Measure resistance from {rail} to {ground} with a multimeter. Write it down: "
        "______. A reading of a few ohms or less usually means a short."
        for rail in shown
    ]
    if not rails:
        before.items.append(
            f"Measure resistance from each power rail to {ground} with a multimeter. "
            "PCBSense did not recognise any power net names on this board."
        )
    elif len(rails) > MOST_RAILS:
        before.items.append(
            f"Do the same for the other {len(rails) - MOST_RAILS} power nets: "
            + ", ".join(rails[MOST_RAILS:]) + "."
        )

    power = Section("First power-on", [
        "Use a bench supply with a current limit. Start with the limit just above the "
        "current you expect at idle.",
        "Switch on and watch the current. If it hits the limit, switch off and look for a short.",
        "Feel for parts that get hot in the first few seconds. Take care: they can burn.",
    ])
    power.items += [
        f"Measure {rail} against {ground}. Expected: ______ V. Measured: ______ V."
        for rail in shown
    ]

    power.items += [
        f"With the board at full load, measure from the {display_name(load.net)} pin of "
        f"{load.source} to {load.part}, in millivolts. Expected: "
        f"{drop_range(load.drop_low, load.drop_high)}. Measured: ______ mV."
        for result in results for load in result.loads
    ]

    signals = Section("Checks for this board's findings")
    number = 0
    for result in results:
        for finding in result.findings:
            number += 1
            if finding.severity is Severity.INFO:
                continue
            where = ""
            if finding.x is not None and finding.y is not None:
                x, y = board.shown(finding.x, finding.y)
                where = f" near x {x:.1f}, y {y:.1f} mm on {finding.layer}"
            signals.items.append(
                f"Finding {number}, {display_name(finding.net)}{where}: {finding.bench_test}"
            )
        if result.status is not CheckStatus.CHECKED:
            signals.items.append(
                f"{result.name}: {result.status.value}. " + " ".join(result.notes)
            )
    if not signals.items:
        signals.items.append(
            "PCBSense found nothing to test here. It only looks for ground gaps, thin "
            "supply tracks and missing capacitors, so still test every function of the board."
        )
    return [before, power, signals]


def to_markdown(board: Board, sections: list[Section]) -> str:
    lines = [f"# Bring-up checklist: {board.path.name}", ""]
    for section in sections:
        lines += [f"## {section.title}", ""]
        lines += [f"- [ ] {item}" for item in section.items]
        lines.append("")
    return "\n".join(lines)
