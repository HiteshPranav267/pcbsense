"""Reads drill files: where the holes are, how wide, and whether copper lines their walls.

Two forms exist. Most programs write Excellon, the language of old drilling machines. There is
no free official specification for it, so this reader follows what real files contain: samples
from KiCad, Eagle, Altium, EasyEDA, Allegro, OrCAD, PADS, Siemens, Zuken, Target, DipTrace,
P-CAD, gEDA, Fritzing and Upverter. X2 drill files are ordinary Gerber files.

Excellon often leaves out the decimal point and does not say where it belongs. So the reader
returns the raw numbers, and `place` tries the possible readings. The right one is the one that
puts the holes on the pads.

Positions are in millimetres with Y pointing DOWN.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from pcbsense.parser.gerber import INCH, Image

XY = tuple[float, float]


@dataclass(frozen=True)
class Hole:
    at: XY
    drill: float
    end: XY | None = None  # a slot runs from `at` to `end`
    plated: bool | None = None  # None: the file does not say
    use: str = ""  # via or pin, if the file says it
    span: tuple[int, int] | None = None  # first and last copper layer, counted from 1


@dataclass(frozen=True)
class Reading:
    """One way to turn the digits of a coordinate into millimetres."""

    unit: float
    whole: int
    decimals: int
    trailing: bool  # True: zeros at the end were left out


@dataclass
class RawHoles:
    """Holes with coordinates as they are written, and the reading the file asks for."""

    spots: list[tuple[int, tuple[str, str], tuple[str, str] | None]] = field(default_factory=list)
    tools: dict[int, dict] = field(default_factory=dict)
    said: Reading | None = None
    certain: bool = False  # the numbers have a decimal point, so nothing has to be guessed
    unit: float | None = None
    plated: bool | None = None
    span: tuple[int, int] | None = None


def looks_like_drill(text: str) -> bool:
    if "%FS" in text or "%ADD" in text:
        return False
    head = text[:20_000]
    return bool(
        re.search(r"^\s*M48\b", head, re.MULTILINE)
        or (re.search(r"^\s*T\d+", head, re.MULTILINE)
            and re.search(r"^\s*(?:G\d\d)?X[+-]?[\d.]+\s*(?:Y[+-]?[\d.]+)?\s*$", head, re.M))
    )


_COORDINATE = re.compile(r"([XY])([+-]?[\d.]+)")
_TOOL = re.compile(r"T(\d+)(.*)")
_SIZE = re.compile(r"C([\d.]+)")
_ALLEGRO_TOOL = re.compile(
    r";\s*T(\d+)\s+Holesize\s+\d+\.\s*=\s*([\d.]+).*?(NON_PLATED|PLATED)\s+(MILS|MM|INCH)", re.I
)


def parse_excellon(text: str) -> RawHoles:
    raw = RawHoles()
    whole = decimals = None
    trailing: bool | None = None
    plated_section: bool | None = None
    tool_use: tuple[bool | None, str] = (None, "")
    tool, routing, down = 0, False, False
    x = y = "0"
    named_sizes: dict[int, float] = {}

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(";") or line.startswith("("):
            shape = re.search(r"FORMAT\s*[=:]\s*\{?(\d)\s*[:.]\s*(\d)", line, re.I)
            if shape:
                whole, decimals = int(shape.group(1)), int(shape.group(2))
            if re.search(r"TYPE\s*=\s*NON_PLATED", line, re.I):
                plated_section = False
            elif re.search(r"TYPE\s*=\s*PLATED", line, re.I):
                plated_section = True
            siemens = re.search(r"Contents:.*?/\s*(Non-Plated|Plated)\s*$", line, re.I)
            if siemens:
                raw.plated = siemens.group(1).lower() == "plated"
            allegro = _ALLEGRO_TOOL.match(line)
            if allegro:
                number, size, kind, unit = allegro.groups()
                mm = {"MILS": INCH / 1000, "MM": 1.0, "INCH": INCH}[unit.upper()]
                named_sizes[int(number)] = float(size) * mm
                raw.tools.setdefault(int(number), {})["plated"] = kind.upper() == "PLATED"
            _x2_comment(line, raw)
            use = re.search(r"TA\.AperFunction,(\w+)(?:,\w+)?(?:,(\w+))?", line)
            if use:
                first, last = use.group(1), use.group(2) or ""
                kind = {"ViaDrill": "via", "ComponentDrill": "pin"}.get(last, "")
                tool_use = ({"Plated": True, "NonPlated": False}.get(first), kind)
            continue
        upper = line.upper().replace(" ", "")
        units = re.match(r"(METRIC|INCH|M71|M72)\b(?:,(LZ|TZ))?(?:,(0+)\.(0+))?", upper)
        if units:
            word, zeros, before, after = units.groups()
            raw.unit = raw.unit or (1.0 if word in ("METRIC", "M71") else INCH)
            if zeros:
                trailing = zeros == "LZ"  # LZ: leading zeros are written, trailing ones are not
            if before:
                whole, decimals = len(before), len(after)
            continue
        if upper == "M30":
            break
        if upper == "M00":  # Allegro: stop, so that someone can put in the next drill
            tool += 1
            continue
        if upper.startswith("T") and (found := _TOOL.match(upper)):
            tool = int(found.group(1))
            size = _SIZE.search(found.group(2))
            if size and tool:
                facts = raw.tools.setdefault(tool, {})
                facts["size"] = float(size.group(1))
                plated, use = tool_use
                facts.setdefault("plated", plated if plated is not None else plated_section)
                facts["use"] = use
                tool_use = (None, "")
            down = False
            continue
        for code in re.findall(r"G(\d+)", upper):
            if code in ("00", "0"):
                routing = True
            elif code in ("05", "5", "81"):
                routing = down = False
        if upper.startswith("M15"):
            down = True
        elif upper.startswith(("M16", "M17")):
            down = False
        if upper.startswith(("G93", "G92")):
            continue
        first, slot, second = upper.partition("G85")
        repeat = re.match(r"R(\d+)", first)
        parts = dict(_COORDINATE.findall(first))
        if not parts:
            continue
        if repeat:  # the same hole again and again, a step further each time
            raw.spots += [(tool, (x, y), ("R", f"{n}|{parts.get('X', '0')}|{parts.get('Y', '0')}"))
                          for n in range(1, min(int(repeat.group(1)), 10_000) + 1)]
            continue
        before_move = (x, y)
        x, y = parts.get("X", x), parts.get("Y", y)
        if slot:
            other = dict(_COORDINATE.findall(second))
            start, (x, y) = (x, y), (other.get("X", x), other.get("Y", y))
            raw.spots.append((tool, start, (x, y)))
        elif not routing:
            raw.spots.append((tool, (x, y), None))
        elif down:
            raw.spots.append((tool, before_move, (x, y)))

    for number, size in named_sizes.items():
        raw.tools[number].setdefault("mm", size)
    numbers = [n for _, start, end in raw.spots for n in (*start, *(end or ()))]
    raw.certain = raw.unit is not None and bool(numbers) and all(
        "." in n or n.strip("+-0") == "" for n in numbers
    )
    if raw.unit is not None:
        usual = (2, 4) if raw.unit == INCH else (3, 3)
        raw.said = Reading(raw.unit, whole or usual[0],
                           usual[1] if decimals is None else decimals, bool(trailing))
    return raw


def _x2_comment(line: str, raw: RawHoles) -> None:
    found = re.search(r"TF\.FileFunction,(\w+),(\d+),(\d+)", line)
    if found:
        raw.plated = {"Plated": True, "NonPlated": False}.get(found.group(1), raw.plated)
        raw.span = (int(found.group(2)), int(found.group(3)))


def _value(text: str, reading: Reading) -> float:
    if "." in text:
        return float(text) * reading.unit
    sign = -1 if text.startswith("-") else 1
    digits = text.lstrip("+-") or "0"
    if reading.trailing:
        digits = digits.ljust(reading.whole + reading.decimals, "0")
        return sign * int(digits) / 10 ** (len(digits) - reading.whole) * reading.unit
    return sign * int(digits) / 10**reading.decimals * reading.unit


def holes(raw: RawHoles, reading: Reading) -> list[Hole]:
    found = []
    for tool, start, end in raw.spots:
        facts = raw.tools.get(tool, {})
        size = facts.get("mm") or facts.get("size", 0.0) * reading.unit
        x, y = _value(start[0], reading), _value(start[1], reading)
        stop = None
        if end and end[0] == "R":
            count, dx, dy = end[1].split("|")
            x += int(count) * _value(dx, reading)
            y += int(count) * _value(dy, reading)
        elif end:
            stop = (_value(end[0], reading), -_value(end[1], reading))
        if stop and math.dist((x, -y), stop) < 1e-6:
            stop = None
        plated = facts.get("plated")
        found.append(Hole((x, -y), size, stop, raw.plated if plated is None else plated,
                          facts.get("use", ""), raw.span))
    return found


def readings(raw: RawHoles) -> list[Reading]:
    """What the file says first, then the other forms that real files use."""
    others = [
        Reading(unit, whole, decimals, trailing)
        for unit in ([raw.unit] if raw.unit else [INCH, 1.0])
        for whole, decimals in ((2, 4), (3, 3), (2, 5), (2, 3), (3, 4), (4, 4), (3, 5), (4, 3),
                                (4, 2), (3, 2), (2, 6))
        for trailing in (False, True)
    ]
    return list(dict.fromkeys([*([raw.said] if raw.said else []), *others]))


def place(raw: RawHoles, on_copper: Callable[[list[Hole]], float]) -> tuple[list[Hole], bool]:
    """The holes in mm, and whether they fit the copper.

    `on_copper` gives the share of the holes that hit a pad. The reading that the file asks for
    is kept if it fits. If not, the best other one is used, but only if nearly all holes fit.
    """
    if raw.certain:
        found = holes(raw, raw.said)
        return found, on_copper(found) >= 0.5
    best: tuple[float, list[Hole]] = (0.0, [])
    for i, reading in enumerate(readings(raw)):
        found = holes(raw, reading)
        share = on_copper(found)
        if i == 0 and raw.said and share >= 0.7:
            return found, True
        if share > best[0] + 1e-9:
            best = (share, found)
    if best[0] >= 0.9 and len(best[1]) >= 3:
        return best[1], True
    return holes(raw, raw.said) if raw.said else [], False


def from_gerber(image: Image) -> list[Hole]:
    """An X2 drill file: a stamp is a hole, a line is a slot."""
    function = image.attributes.get(".FileFunction", ())
    plated = {"Plated": True, "NonPlated": False}.get(function[0] if function else "")
    span = None
    if len(function) >= 3 and function[1].isdigit() and function[2].isdigit():
        span = (int(function[1]), int(function[2]))
    found = []
    for drawn in image.objects:
        if drawn.aperture is None or not drawn.dark:
            continue
        use = {"ViaDrill": "via", "ComponentDrill": "pin"}.get(drawn.role, "")
        end = drawn.end if drawn.kind == "draw" and drawn.end != drawn.at else None
        found.append(Hole(drawn.at, min(drawn.aperture.size), end, plated, use, span))
    return found
