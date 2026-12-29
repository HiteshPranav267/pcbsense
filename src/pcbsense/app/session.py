"""One open board and the user's choices. Knows nothing about the web.

`pcbsense open` calls it through a small local server. The web page on GitHub calls the same
code inside the browser. Either way the board stays on the user's computer.
"""

from __future__ import annotations

import base64
import binascii
import glob
import json
import re
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from pcbsense import __version__
from pcbsense.app import whatif
from pcbsense.app.scene import board_scene, signal_routes
from pcbsense.checks import run_checks
from pcbsense.config import Config, GerberConfig, GroundGapConfig, parse_config
from pcbsense.model import Board
from pcbsense.nets import display_name, is_ground, is_power, volts_from_name
from pcbsense.parser import BoardError, LayersUnclear, open_files, parse_board, rename
from pcbsense.parser.fabrication import largest_unnamed
from pcbsense.report.checklist import build_checklist
from pcbsense.report.html_report import to_html

LIMITS = ("min_detour_mm", "long_run_mm", "high_severity_mm")


class Session:
    def __init__(self, config: Config | None = None) -> None:
        self.base = config or Config()
        self.board: Board | None = None  # with the names the user gave
        self.unnamed_board: Board | None = None  # as it was read
        self.config = self.base
        self.change = whatif.WhatIf()

    def open_text(self, name: str, text: str, choices: dict | None = None) -> dict:
        """Read a new board. If it cannot be read, the old one stays open."""
        return self._opened(parse_board(text, Path(_short(name))), choices or {})

    def open_files(self, name: str, files: dict[str, str], choices: dict | None = None) -> dict:
        """Read a set of files, sent as base64: Gerber and drill files, or a zip of them.

        If the layers are not clear, the answer is a question instead of a result.
        """
        try:
            data = {n: base64.b64decode(text, validate=True) for n, text in files.items()}
        except binascii.Error:
            raise BoardError("The files did not arrive in one piece. Try again.") from None
        choices = choices or {}
        layers = self._config(choices).gerber.layers
        try:
            board = open_files(_short(name), data, layers)
        except LayersUnclear as question:
            return {"question": str(question), "files": [
                {"name": n, "layer": guess} for n, guess in question.files
            ]}
        return self._opened(board, choices)

    def _opened(self, board: Board, choices: dict) -> dict:
        before = self.board, self.unnamed_board
        self.board = self.unnamed_board = board
        try:
            return self.check(choices)
        except Exception:
            self.board, self.unnamed_board = before
            raise

    def check(self, choices: dict[str, Any]) -> dict:
        """Run the checks with the choices made on the page, and return all the page needs."""
        if self.board is None:
            raise BoardError("No board is open.")
        self.config = self._config(choices)
        self.board = rename(self.unnamed_board, self.config.gerber.names)
        self.change = _change(choices.get("whatif") or {})
        board = whatif.apply(self.board, self.config, self.change)
        results = run_checks(board, self.config)
        return {
            "version": __version__,
            "file": self.board.path.name,
            "facts": {
                "layers": len(board.copper_layers), "nets": len(board.nets),
                "tracks": len(board.tracks), "vias": len(board.vias),
            },
            "warnings": board.warnings,
            "gerber": board.from_gerber,
            "names": self.config.gerber.names,
            "unnamed": sorted(board.unnamed),
            "largest": self._largest(),
            "scene": board_scene(board, self.config),
            "results": [asdict(result) for result in results],
            "routes": signal_routes(board, results),
            "checklist": [
                asdict(section) for section in build_checklist(board, results, self.config)
            ],
            "nets": self._net_states(results),
            "rails": self._rails(),
            "too_close": whatif.too_close(self.board, self.change),
            "limits": {key: getattr(self.config.ground_gap, key) for key in LIMITS},
            "normal_limits": {key: getattr(GroundGapConfig(), key) for key in LIMITS},
            "clearance": max(
                (z.clearance for z in self.board.zones if z.fills and not z.is_teardrop),
                default=None,
            ),
            "whatif": bool(self.change),
        }

    def report(self) -> str:
        """The HTML report. It is always about the real board, never about a tried-out repair."""
        if self.board is None:
            raise BoardError("No board is open.")
        return to_html(self.board, run_checks(self.board, self.config), self.config)

    def settings(self) -> str:
        return to_toml(self.config)

    def _config(self, choices: dict[str, Any]) -> Config:
        limits = {k: float(v) for k, v in (choices.get("limits") or {}).items() if k in LIMITS}
        nets = self.base.nets
        rails = {net: asdict(rail) for net, rail in self.base.power.rails.items()}
        for net, rail in (choices.get("rails") or {}).items():
            rails.pop(net, None)
            if rail:
                rails[net] = rail
        given = choices.get("gerber") or {}
        config = replace(
            self.base,
            gerber=GerberConfig(
                {**self.base.gerber.names, **(given.get("names") or {})},
                {**self.base.gerber.layers, **(given.get("layers") or {})},
            ),
            nets=replace(
                nets,
                fast=[*nets.fast, *(glob.escape(n) for n in choices.get("fast") or [])],
                ignore=[*nets.ignore, *(glob.escape(n) for n in choices.get("ignore") or [])],
            ),
            ground_gap=replace(self.base.ground_gap, **limits),
            power=replace(self.base.power, rails=rails),
        )
        return parse_config(asdict(config))  # the same type checks as for a settings file

    def _largest(self) -> dict | None:
        """The largest copper area without a name. The page asks if it is ground."""
        found = largest_unnamed(self.board) if self.board.from_gerber else None
        if found is None:
            return None
        net, place, area = found
        return {"net": net, "place": place, "layer": place.split()[0], "area": round(area)}

    def _rails(self) -> list[dict]:
        """Every net that joins two parts or more, with what the user said about it."""
        parts: dict[str, list[str]] = {}
        for pad in self.board.pads:
            if pad.net and not is_ground(pad.net, self.config.nets):
                known = parts.setdefault(pad.net, [])
                if pad.footprint and pad.footprint not in known:
                    known.append(pad.footprint)
        value = {f.ref: f.value for f in self.board.footprints}
        given = self.config.power.rails
        rails = [
            {
                "name": net, "label": display_name(net),
                "power": is_power(net, self.config.nets), "volts": volts_from_name(net),
                "parts": [{"ref": ref, "value": value.get(ref, "")} for ref in refs],
                "given": asdict(given[net]) if net in given else None,
                "width": min((t.width for t in self.board.tracks if t.net == net), default=None),
            }
            for net, refs in parts.items() if len(refs) >= 2
        ]
        return sorted(rails, key=lambda r: (not r["power"], -len(r["parts"]), r["label"]))

    def _net_states(self, results: list) -> list[dict]:
        """Every routed signal, and whether it was checked. Fast ones first."""
        fast = {net.name: net for result in results for net in result.checked_nets}
        length: dict[str, float] = {}
        for track in self.board.tracks:
            dx, dy = track.end[0] - track.start[0], track.end[1] - track.start[1]
            length[track.net] = length.get(track.net, 0.0) + (dx * dx + dy * dy) ** 0.5
        return sorted(
            (
                {
                    "name": net, "label": display_name(net), "fast": net in fast,
                    "reason": fast[net].reason if net in fast else "",
                    "confidence": fast[net].confidence if net in fast else "",
                    "length": round(mm, 1),
                }
                for net, mm in length.items() if net
            ),
            key=lambda n: (not n["fast"], n["label"].lower()),
        )


def _short(name: str) -> str:
    return Path(name.replace("\\", "/")).name or "board"


def _change(data: dict[str, Any]) -> whatif.WhatIf:
    clearance = data.get("clearance")
    return whatif.WhatIf(
        frozenset((str(net), str(layer)) for net, layer in data.get("removed") or []),
        None if clearance is None else min(max(float(clearance), 0.05), 2.0),
        tuple((str(net), min(max(float(mm), 0.05), 20.0))
              for net, mm in (data.get("widths") or {}).items()),
    )


def to_toml(config: Config) -> str:
    """Only what differs from the defaults, in the form that `--config` reads."""
    normal, given = asdict(Config()), asdict(config)
    lines = ["# Saved by PCBSense. Use it with: pcbsense check board.kicad_pcb --config THIS_FILE"]
    tables: list[str] = []
    for section, values in given.items():
        tables += _table(
            [section], {k: v for k, v in values.items() if v != normal[section][k]}
        )
    return "\n".join([*lines, *(tables or ["# Everything is at its normal value."])]) + "\n"


def _table(path: list[str], values: dict[str, Any]) -> list[str]:
    """A TOML section, followed by the sections inside it."""
    plain = [f"{_key(k)} = {_toml(v)}" for k, v in values.items()
             if v is not None and not isinstance(v, dict)]
    lines = ["", f"[{'.'.join(map(_key, path))}]", *plain] if plain else []
    for key, inner in values.items():
        if isinstance(inner, dict):
            lines += _table([*path, key], inner)
    return lines


def _key(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else _toml(name)


def _toml(value: Any) -> str:
    # A JSON string, number, true/false or list of strings is also valid TOML.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def call(session: Session, action: str, data: dict[str, Any]) -> Any:
    """The few things the page may ask for."""
    if action == "open":
        return session.open_text(str(data["name"]), str(data["text"]), data.get("choices"))
    if action == "open_files":
        files = {str(n): str(text) for n, text in data["files"].items()}
        return session.open_files(str(data["name"]), files, data.get("choices"))
    if action == "check":
        return session.check(data)
    if action == "report":
        return {"text": session.report()}
    if action == "settings":
        return {"text": session.settings()}
    raise BoardError(f"Unknown action: {action}")
