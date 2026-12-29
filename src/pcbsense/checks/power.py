"""Finds supply tracks that are too thin for their current, and supplies that lose too much.

For each power net the user describes:

1. Turn its copper into a resistor network and work out the current in every piece of track.
2. Compare each track's width with the width IPC-2221 asks for at that current.
3. Compare the voltage lost on the way to each load with the limit.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import LineString

from pcbsense.checks import power_text as text
from pcbsense.config import Config, RailConfig
from pcbsense.geometry import lines_only
from pcbsense.model import (
    Board,
    CheckResult,
    CheckStatus,
    Confidence,
    Finding,
    RailLoad,
    Severity,
)
from pcbsense.nets import display_name, matches, volts_from_name
from pcbsense.network import NetCopper, Piece, Solution
from pcbsense.physics.power import (
    resistivity_ohm_m,
    temperature_rise_c,
    width_for_current_mm,
)

CHECK_NAME = "Supply tracks"

# The drop is shown as a range. Low: a board at 20 °C with its full copper thickness. High: a
# warm board at 60 °C with copper 20 % thinner, a round allowance for how boards are made.
HIGH_DROP = resistivity_ohm_m(60) / resistivity_ohm_m(20) / 0.8

# Rounding: 0.399 mm is not "thinner than 0.4 mm".
CLOSE_ENOUGH = 0.98

# Above this rise the formula has no data, and a short piece is no longer harmless either.
FORMULA_LIMIT_C = 100.0


class _Skip(Exception):
    """This net cannot be checked. The message says why, and what is needed."""


def check_power(board: Board, config: Config) -> CheckResult:
    rails = config.power.rails
    if not rails:
        return CheckResult(
            CHECK_NAME, CheckStatus.NOT_CHECKED,
            "No currents were given.",
            notes=["List them under [power.rails] in a settings file. See examples/pcbsense.toml."],
        )
    result = CheckResult(CHECK_NAME, CheckStatus.CHECKED, "")
    checked, skipped = [], 0
    for name, rail in rails.items():
        try:
            net = _find_net(board, name)
            _check_rail(board, config, net, rail, result)
            checked.append(display_name(net))
        except _Skip as reason:
            skipped += 1
            result.notes.append(f"{display_name(name)} was not checked. {reason}")
    if not checked:
        result.status = CheckStatus.NOT_CHECKED
        result.summary = "None of the power nets you described could be checked."
        return result
    if skipped or result.notes:
        result.status = CheckStatus.PARTIAL
    result.summary = (
        f"Worked out the current in {text.join_names(checked)}, from the amps you gave."
    )
    return result


def _find_net(board: Board, name: str) -> str:
    if name in board.nets:
        return name
    found = [net for net in board.nets if matches(net, [name])]
    if len(found) == 1:
        return found[0]
    if not found:
        raise _Skip("There is no net with this name on the board.")
    raise _Skip(f"The name fits {len(found)} nets: {text.join_names(found)}. Write it in full.")


def _thickness(board: Board, config: Config, layer: str) -> tuple[float, bool]:
    """Copper thickness in mm, and whether the board file says it."""
    for entry in board.stackup:
        if entry.name == layer and entry.thickness:
            return entry.thickness, True
    return config.power.copper_um / 1000, False


def _check_rail(
    board: Board, config: Config, net: str, rail: RailConfig, result: CheckResult
) -> None:
    zones = [z for z in board.zones if z.net == net and z.fill_enabled and not z.is_teardrop]
    if zones and not any(z.fills for z in zones):
        raise _Skip("Its zones are not filled, so the file does not contain the real copper. "
                    "In KiCad, press B to refill all zones, save, and check again.")
    copper = NetCopper(board, net, lambda layer: _thickness(board, config, layer)[0])
    source = copper.pads_of(rail.source)
    pins = {part: copper.pads_of(part) for part in rail.loads}
    missing = [part for part, nodes in [(rail.source, source), *pins.items()] if not nodes]
    if missing and board.from_gerber and not any(pad.footprint for pad in board.pads):
        raise _Skip("These Gerber files do not say which pad belongs to which part. Export them "
                    "as Gerber X2, or add an IPC-D-356 netlist to the files.")
    if missing:
        raise _Skip(f"No pin of {text.join_names(missing)} is on this net.")
    # How a chip shares its current between its pins is not known. Equal parts is the fairest.
    loads = [
        (node, rail.loads[part] / len(nodes)) for part, nodes in pins.items() for node in nodes
    ]
    try:
        solution = copper.solve(source, loads)
    except ArithmeticError as error:
        raise _Skip(f"{error}. Please report this board, if you may share it.") from None
    apart = [part for part, nodes in pins.items() if not solution.reached[nodes].all()]
    if apart:
        raise _Skip(
            f"Not every pin of {text.join_names(apart)} is joined by copper to {rail.source}. "
            "Finish the tracks, or refill the zones (B in KiCad), and check again."
        )
    volts = rail.volts or volts_from_name(net)
    worst = {part: max(nodes, key=lambda n: solution.volts[n]) for part, nodes in pins.items()}
    drops = {part: abs(float(solution.volts[node])) for part, node in worst.items()}
    result.loads += [
        RailLoad(net, rail.source, part, amps, volts, drops[part], drops[part] * HIGH_DROP)
        for part, amps in rail.loads.items()
    ]
    result.findings += _narrow_tracks(board, config, net, solution)
    if volts is None:
        result.notes.append(
            f"The voltage lost on {display_name(net)} was worked out but not judged, because "
            f"its name does not say its voltage. Give it with volts, e.g. volts = 5."
        )
        return
    limit = volts * config.power.max_drop_percent / 100
    if limit <= 0 or max(drops.values()) * HIGH_DROP <= limit:
        return
    part = max(drops, key=lambda p: drops[p])
    result.findings.append(_drop_finding(
        board, config, net, rail, part, copper, solution, source, worst[part], volts, limit,
        [p for p in drops if p != part and drops[p] > limit],
    ))


# ---------------------------------------------------------------- width
def _narrow_tracks(
    board: Board, config: Config, net: str, solution: Solution
) -> list[Finding]:
    settings = config.power
    outer = {board.copper_layers[0], board.copper_layers[-1]}
    by_layer: dict[str, list[tuple[Piece, float, float]]] = defaultdict(list)
    for piece in solution.pieces:
        if piece.kind != "track" or not solution.reached[piece.a]:
            continue
        amps, inner = solution.amps(piece), piece.layer not in outer
        thickness, _ = _thickness(board, config, piece.layer)
        needed = width_for_current_mm(amps, settings.max_rise_c, thickness, inner)
        if piece.width < needed * CLOSE_ENOUGH:
            by_layer[piece.layer].append((piece, amps, needed))

    findings = []
    for layer, narrow in by_layer.items():
        thickness, known = _thickness(board, config, layer)
        for run in _runs(narrow):
            length = sum(piece.line.length for piece, *_ in run)
            rises = [temperature_rise_c(amps, piece.width, thickness, layer not in outer)
                     for piece, amps, _ in run]
            rise = max(rises)
            if length <= settings.short_neck_mm and rise < FORMULA_LIMIT_C:
                continue
            piece, amps, needed = run[rises.index(rise)]
            severity = (
                Severity.HIGH if rise >= settings.high_rise_c
                else Severity.MEDIUM if rise >= 2 * settings.max_rise_c else Severity.LOW
            )
            paths = _joined([p.line for p, *_ in run])
            spot = piece.line.interpolate(0.5, normalized=True)
            facts = text.Narrow(
                net, layer, length, piece.width, needed, amps, rise, settings.max_rise_c,
                thickness, known, layer not in outer,
            )
            findings.append(Finding(
                rule_id="PWR-WIDTH", title=text.width_title(facts), severity=severity,
                confidence=Confidence.HIGH if known else Confidence.MEDIUM,
                net=net, layer=layer, x=round(spot.x, 3), y=round(spot.y, 3),
                measured=text.width_measured(facts), limit=text.width_limit(facts),
                what=text.width_what(facts), why=text.width_why(facts),
                fix=text.width_fix(facts), bench_test=text.width_test(facts), gap_paths=paths,
            ))
    return findings


def _runs(narrow: list[tuple[Piece, float, float]]) -> list[list[tuple[Piece, float, float]]]:
    """Pieces that touch are one problem."""
    at_joint: dict[int, list[int]] = defaultdict(list)
    for i, (piece, *_) in enumerate(narrow):
        at_joint[piece.a].append(i)
        at_joint[piece.b].append(i)
    runs, seen = [], set()
    for first in range(len(narrow)):
        if first in seen:
            continue
        seen.add(first)
        run, waiting = [], [first]
        while waiting:
            i = waiting.pop()
            run.append(narrow[i])
            for joint in (narrow[i][0].a, narrow[i][0].b):
                for j in at_joint[joint]:
                    if j not in seen:
                        seen.add(j)
                        waiting.append(j)
        runs.append(run)
    return runs


def _joined(lines: list[LineString]) -> list[list[tuple[float, float]]]:
    """Longest first, because the close-up in the report is centred on the first one."""
    merged = lines_only(shapely.line_merge(shapely.union_all(lines)))
    return [
        [(round(x, 4), round(y, 4)) for x, y in line.coords]
        for line in sorted(merged, key=lambda line: -line.length)
    ]


# ---------------------------------------------------------------- voltage drop
def _drop_finding(
    board: Board, config: Config, net: str, rail: RailConfig, part: str, copper: NetCopper,
    solution: Solution, source: list[int], node: int, volts: float, limit: float,
    others: list[str],
) -> Finding:
    drop = abs(float(solution.volts[node]))
    lost: dict[tuple[str, str, float], float] = defaultdict(float)
    lines: dict[tuple[str, str, float], list[LineString]] = defaultdict(list)
    layers = set()
    for piece in _way_back(solution, source, node):
        key = (piece.kind, piece.layer, piece.width)
        lost[key] += solution.amps(piece) * piece.ohms
        if piece.line is not None:
            lines[key].append(piece.line)
        if piece.layer:
            layers.add(piece.layer)
    worst = max(lost, key=lambda key: lost[key])
    kind, layer, width = worst
    paths = _joined(lines[worst]) if lines[worst] else []
    if paths:
        spot = LineString(paths[0]).interpolate(0.5, normalized=True)
        x, y = spot.x, spot.y
    else:
        pad = next(p for p in board.pads if p.footprint == part and p.net == net)
        (x, y), layer = pad.at, layer or pad.layers[0]
    # Every layer counts, because each one may come from the file or from the assumption.
    known = all(_thickness(board, config, name)[1] for name in layers or {layer})
    if drop > 2 * limit:
        severity = Severity.HIGH
    else:
        severity = Severity.MEDIUM if drop > limit else Severity.LOW
    facts = text.Drop(
        net, rail.source, part, rail.loads[part], volts, drop, drop * HIGH_DROP, limit,
        config.power.max_drop_percent, kind, layer, width,
        sum(line.length for line in lines[worst]), lost[worst] / drop, tuple(others), known,
    )
    confidence = Confidence.HIGH if known else Confidence.MEDIUM
    return Finding(
        rule_id="PWR-DROP", title=text.drop_title(facts), severity=severity,
        confidence=confidence if drop > limit else confidence.lowered(),
        net=net, layer=layer, x=round(x, 3), y=round(y, 3),
        measured=text.drop_measured(facts), limit=text.drop_limit(facts),
        what=text.drop_what(facts), why=text.drop_why(facts), fix=text.drop_fix(facts),
        bench_test=text.drop_test(facts), gap_paths=paths,
    )


def _way_back(solution: Solution, source: list[int], node: int) -> list[Piece]:
    """From the load to the source, at every joint along the piece with the most current."""
    at_joint: dict[int, list[Piece]] = defaultdict(list)
    for piece in solution.pieces:
        at_joint[piece.a].append(piece)
        at_joint[piece.b].append(piece)
    volts: np.ndarray = solution.volts
    way, ends = [], set(source)
    while node not in ends:
        # `volts` is the drop seen from the source, so it shrinks on the way back.
        uphill = [
            (solution.amps(p), i) for i, p in enumerate(at_joint[node])
            if volts[p.a if p.b == node else p.b] < volts[node]
        ]
        if not uphill:
            break
        piece = at_joint[node][max(uphill)[1]]
        way.append(piece)
        node = piece.a if piece.b == node else piece.b
    return way
