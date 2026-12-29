"""Opens whatever the user has: a .kicad_pcb file, a zip, or a folder with Gerber files."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath

from pcbsense.config import GerberConfig
from pcbsense.model import Board
from pcbsense.parser import kicad
from pcbsense.parser.fabrication import (
    Files,
    load_fabrication,
    read_folder,
    rename,
    text_of,
    unpack,
)
from pcbsense.parser.gerber import looks_like_gerber
from pcbsense.parser.kicad import BoardError


def load_board(path: str | Path, gerber: GerberConfig | None = None) -> Board:
    """Read a board from the disk. `gerber` holds the names and layers the user gave.

    Raises `LayersUnclear` if the user has to say which Gerber file is which layer.
    """
    path = Path(path)
    if path.suffix.lower() == ".kicad_pcb":
        return kicad.load_board(path)
    gerber = gerber or GerberConfig()
    board = open_files(path.name, read_files(path), gerber.layers)
    return replace(rename(board, gerber.names), path=path)


def read_files(path: Path) -> Files:
    """The content of a folder, a zip or a single file."""
    if path.is_dir():
        return read_folder(path)
    try:
        return {path.name: path.read_bytes()}
    except FileNotFoundError:
        raise BoardError(f"File not found: {path}") from None
    except OSError as error:
        raise BoardError(f"Cannot read {path}: {error}") from None


def open_files(name: str, files: Mapping[str, bytes],
               layers: Mapping[str, str] | None = None) -> Board:
    """Read a board from files in memory. Names of nets are not changed here."""
    files = unpack(files)
    boards = [n for n in files if n.lower().endswith(".kicad_pcb")
              and not PurePosixPath(n).name.startswith(("_autosave", "~"))]
    gerbers = [n for n, data in files.items() if looks_like_gerber(text_of(data))]
    if len(boards) == 1:
        inner = PurePosixPath(boards[0]).name
        board = kicad.parse_board(text_of(files[boards[0]]), Path(inner))
        if gerbers:
            board.warnings.append(
                f"There are Gerber files here too. PCBSense used {inner}, because a KiCad board "
                "says more than Gerber files do. Open the Gerber files alone to check those."
            )
        return board
    if len(boards) > 1 and not gerbers:
        raise BoardError("There is more than one KiCad board in here. Open one of them.")
    if len(files) == 1 and gerbers:
        raise BoardError(
            f"{name} is only one Gerber file. A board has one for each layer. Open the folder or "
            "the .zip that has all of them, with the drill files."
        )
    return load_fabrication(name, files, layers)
