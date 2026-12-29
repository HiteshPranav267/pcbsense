"""Command line: `pcbsense open`, `pcbsense info` and `pcbsense check`."""

from __future__ import annotations

import argparse
import contextlib
import sys
from collections import Counter
from pathlib import Path

from pcbsense import __version__
from pcbsense.checks import run_checks
from pcbsense.checks.decoupling import CHECK_NAME as CAPACITOR_CHECK
from pcbsense.checks.power_text import current, drop_range
from pcbsense.config import Config, ConfigError, load_config
from pcbsense.model import Board, CheckResult, CheckStatus, Severity
from pcbsense.nets import display_name
from pcbsense.parser import BoardError, LayersUnclear, load_board
from pcbsense.parser.fabrication import largest_unnamed
from pcbsense.report.checklist import build_checklist, to_markdown
from pcbsense.report.html_report import to_html
from pcbsense.report.json_report import to_json

BOARD = "a .kicad_pcb file, or a .zip or folder with Gerber files"
EXIT_OK, EXIT_FINDINGS, EXIT_ERROR = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pcbsense",
        description="Finds layout mistakes in circuit boards and explains them. Reads KiCad boards "
                    "and Gerber files. Runs offline.",
    )
    parser.add_argument("--version", action="version", version=f"pcbsense {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    page = commands.add_parser("open", help="look at a board in your browser and try repairs")
    page.add_argument("board", type=Path, nargs="?", help=f"{BOARD} (or drop one later)")
    page.add_argument("--config", type=Path, help="settings file (.toml)")
    page.add_argument("--port", type=int, default=0, help="use this port instead of a free one")
    page.add_argument("--no-browser", action="store_true", help="do not start the browser")

    info = commands.add_parser("info", help="show what is in a board file")
    info.add_argument("board", type=Path, help=BOARD)
    info.add_argument("--config", type=Path, help="settings file (.toml)")

    check = commands.add_parser("check", help="check a board and write a report")
    check.add_argument("board", type=Path, help=BOARD)
    check.add_argument("--config", type=Path, help="settings file (.toml)")
    check.add_argument("--out", type=Path, help="write an HTML report here")
    check.add_argument("--json", type=Path, help="write the results as JSON here")
    check.add_argument("--checklist", type=Path, help="write the bring-up checklist here (.md)")
    check.add_argument(
        "--fail-on", choices=["low", "medium", "high"],
        help="exit with code 1 if a finding is at least this severe (for scripts and CI)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # old Windows consoles cannot print every character
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        if args.command == "info":
            print(board_info(load_board(args.board, load_config(args.config).gerber)))
            return EXIT_OK
        if args.command == "open":
            from pcbsense.app.server import serve

            config = load_config(args.config)
            if args.board is not None:
                with contextlib.suppress(LayersUnclear):  # the page asks for them
                    load_board(args.board, config.gerber)  # a wrong path should fail here
            serve(config, args.board, args.port, not args.no_browser)
            return EXIT_OK
        return _check(args)
    except LayersUnclear as error:
        print(layer_help(error), file=sys.stderr)
    except (BoardError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
    return EXIT_ERROR


def _check(args: argparse.Namespace) -> int:
    config: Config = load_config(args.config)
    board = load_board(args.board, config.gerber)
    results = run_checks(board, config)
    print(summary(board, results))
    outputs = [
        (args.out, lambda: to_html(board, results, config)),
        (args.json, lambda: to_json(board, results, config)),
        (args.checklist, lambda: to_markdown(board, build_checklist(board, results, config))),
    ]
    for path, build in outputs:
        if path is not None:
            if path.resolve() == args.board.resolve():
                raise BoardError("The output file is the board file. Choose another name.")
            if path.is_dir():
                raise BoardError(f"{path} is a folder. Give the name of a file to write.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(build(), encoding="utf-8", newline="\n")
            print(f"Wrote {path}")
    if args.fail_on:
        limit = Severity(args.fail_on).rank
        if any(f.severity.rank >= limit for r in results for f in r.findings):
            return EXIT_FINDINGS
    return EXIT_OK


def layer_help(error: LayersUnclear) -> str:
    """What to write into the settings file when the order of the layers is not clear."""
    lines = [f"error: {error}", "", "Say it in a settings file, and give it with --config:", "",
             "[gerber.layers]"]
    for name, guess in error.files:
        if guess != "skip":
            lines.append(f'"{name}" = "{guess or "?"}"')
    lines += ["", "Use F.Cu for the top, In1.Cu, In2.Cu ... for the inner layers from top to "
              "bottom, B.Cu for the bottom, and outline, drill or skip for the rest.",
              "pcbsense open asks the same with a form."]
    return "\n".join(lines)


def summary(board: Board, results: list[CheckResult]) -> str:
    lines = [board.path.name]
    lines += [f"  warning: {warning}" for warning in board.warnings]
    number = 0
    for result in results:
        lines.append(f"  {result.name}: {result.status}. {result.summary}")
        lines += [f"    {note}" for note in result.notes]
        for load in result.loads:
            lines.append(
                f"    {display_name(load.net)}, {load.source} to {load.part} at "
                f"{current(load.amps)}: {drop_range(load.drop_low, load.drop_high)} lost"
            )
        for finding in result.findings:
            number += 1
            place = finding.layer
            if finding.x is not None:
                x, y = board.shown(finding.x, finding.y)
                place += f" at ({x:.1f}, {y:.1f})"
            lines.append(
                f"  {number}. [{finding.severity}, {finding.confidence} confidence] "
                f"{finding.title}"
            )
            lines.append(f"     {place}: {finding.measured}")
        if result.muted:
            lines.append(f"  {result.muted} muted finding(s) not shown")
        looked = result.checked_nets or result.loads or (
            result.name == CAPACITOR_CHECK and result.status is not CheckStatus.NOT_CHECKED
        )
        if not result.findings and looked:
            lines.append("  No findings.")
    return "\n".join(lines)


def board_info(board: Board) -> str:
    if board.from_gerber:
        return _gerber_info(board)
    tracks = Counter(track.layer for track in board.tracks)
    arcs = sum(1 for track in board.tracks if track.mid is not None)
    lines = [
        board.path.name,
        f"  Saved by:   {board.generator or 'unknown'} (format {board.format_version})",
        f"  Thickness:  {board.thickness or 'unknown'} mm",
        f"  Nets:       {len(board.nets)}",
        f"  Tracks:     {len(board.tracks)} pieces, {arcs} of them arcs",
        f"  Vias:       {len(board.vias)}",
        f"  Footprints: {len(board.footprints)} with {len(board.pads)} pads",
        "",
        "  Copper layers, top to bottom:",
    ]
    for layer in board.copper_layers:
        nets = Counter(z.net or "no net" for z in board.zones for f in z.fills if f.layer == layer)
        zones = ", ".join(name for name, _ in nets.most_common(4)) or "none"
        lines.append(f"    {layer:<8} {tracks[layer]:>6} track pieces   filled zones: {zones}")
    drawn = [z for z in board.zones if z.fill_enabled and not z.is_teardrop]
    unfilled = sum(1 for zone in drawn if not zone.fills)
    lines += ["", f"  Zones:      {len(drawn)}, {unfilled} of them without any fill"]
    if drawn and unfilled == len(drawn):
        lines.append("  No zone is filled. In KiCad, press B to refill zones, then save.")
    lines += [f"  warning: {warning}" for warning in board.warnings]
    return "\n".join(lines)


def _gerber_info(board: Board) -> str:
    tracks = Counter(track.layer for track in board.tracks)
    areas = Counter(shape.layer for shape in board.copper_shapes)
    parts = [part.ref for part in board.footprints if part.ref]
    named = len(board.nets) - len(board.unnamed)
    lines = [
        board.path.name,
        f"  Read from:  {board.generator}",
        f"  Thickness:  {board.thickness or 'unknown'} mm",
        f"  Nets:       {len(board.nets)}, {named} of them with a name",
        f"  Tracks:     {len(board.tracks)} pieces",
        f"  Vias:       {len(board.vias)}",
        f"  Pads:       {len(board.pads)}"
        + (f" of {len(parts)} parts" if parts else ", not known of which parts"),
        "",
        "  Copper layers, top to bottom:",
    ]
    for layer in board.copper_layers:
        lines.append(f"    {layer:<8} {tracks[layer]:>6} track pieces, {areas[layer]} areas")
    largest = largest_unnamed(board)
    if largest:
        lines += ["", f"  Largest area without a name: {largest[2]:.0f} mm² at {largest[1]}"]
    lines += [f"  warning: {warning}" for warning in board.warnings]
    return "\n".join(lines)
