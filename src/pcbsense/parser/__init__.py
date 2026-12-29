"""Reads .kicad_pcb files into the PCBSense data model."""

from pcbsense.parser.kicad import BoardError, load_board, parse_board

__all__ = ["BoardError", "load_board", "parse_board"]
