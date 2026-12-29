"""Reads an IPC-D-356 netlist: a list of pads with their net, part, pin and place.

Board makers use it for the electrical test. For PCBSense it gives names to the copper of plain
Gerber files. Nearly every layout program can write one.

The standard itself is not free. The columns follow the files that KiCad, Allegro and Eagle
write, and the loader checks that the points really land on copper.
Positions are in millimetres with Y pointing DOWN.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TestPoint:
    net: str  # "" for a pad without a net
    part: str  # "" for a via
    pin: str
    at: tuple[float, float]
    side: int  # the copper layer that can be reached, counted from 1. 0: both sides
    size: tuple[float, float] = (0.0, 0.0)  # of the pad. A second size of 0 means round
    turn: float = 0.0  # degrees


_PLACE = re.compile(
    r"A(\d\d)X\s*([+-]?\d+)\s*Y\s*([+-]?\d+)(?:X\s*(\d+)\s*(?:Y\s*(\d+))?\s*(?:R\s*(\d+))?)?"
)
# 0 and 2 count in 0.0001 inch, 1 counts in 0.001 mm.
_UNITS = {"0": 0.00254, "1": 0.001, "2": 0.00254}


def looks_like_netlist(text: str) -> bool:
    return bool(re.search(r"^3[12]7.{14,40}A\d\dX", text[:400_000], re.MULTILINE))


def parse_ipc356(text: str) -> list[TestPoint]:
    unit = _UNITS["0"]
    long_names: dict[str, str] = {}
    points = []
    for line in text.splitlines():
        if line.startswith(("P", "C")):
            units = re.match(r"P\s+UNITS\s+CUST\s+([012])", line)
            if units:
                unit = _UNITS[units.group(1)]
            name = re.match(r"[PC]\s+NNAME(\S+)\s+(\S.*?)\s*$", line)
            if name:  # a net name that does not fit in 14 characters
                long_names[name.group(1)] = long_names["NNAME" + name.group(1)] = name.group(2)
            continue
        if line[:3] not in ("317", "327"):
            continue
        place = _PLACE.search(line, 31)
        if not place:
            continue
        net = line[3:17].strip()
        net = long_names.get(net, net)
        if net.upper() in ("N/C", "NC", ""):
            net = ""
        part, pin = line[20:26].strip(), line[27:31].strip()
        if part.upper() == "VIA":
            part = pin = ""
        x, y = float(place.group(2)) * unit, float(place.group(3)) * unit
        size = (float(place.group(4) or 0) * unit, float(place.group(5) or 0) * unit)
        points.append(TestPoint(
            net, part, pin, (x, -y), int(place.group(1)), size, float(place.group(6) or 0)
        ))
    return points


def layer_numbers(text: str) -> dict[str, int]:
    """Allegro adds a table with the names of the copper layers from top to bottom."""
    return {
        name.upper(): int(number) for name, number in re.findall(
            r"^C\s+(\S+)\s+COPPER\s+(?:CONDUCTOR|PLANE)\s+\w+\s+(\d+)\s*$", text, re.MULTILINE
        )
    }
