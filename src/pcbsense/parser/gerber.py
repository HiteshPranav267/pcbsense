"""Reads one Gerber file (RS-274X, X2 and X3) into a list of the things it draws.

A Gerber file is a list of orders for a pen: choose a pen, move, draw a line, stamp a pad, fill
an area. It says what copper looks like. Only X2 files also say which net it belongs to.

Follows the Gerber Layer Format Specification, revision 2024.05, by Ucamco. The older forms of
chapter 8 that real programs still write are read as well.

The result is in millimetres with Y pointing DOWN, like the rest of PCBSense.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

from shapely import affinity
from shapely.geometry.base import BaseGeometry

from pcbsense.geometry import arc_points, polygon_from_ring
from pcbsense.parser.apertures import Aperture, ApertureError, from_shape, macro, standard

XY = tuple[float, float]
INCH = 25.4
MOST_OBJECTS = 5_000_000  # a repeated panel must not fill the memory


class GerberError(ValueError):
    """This file cannot be read. The message is meant for the user."""


@dataclass(frozen=True, slots=True)
class Drawn:
    """One line, stamp or filled area."""

    kind: str  # draw, flash or region
    dark: bool  # False: it rubs out what was drawn before it
    at: XY
    end: XY = (0.0, 0.0)  # draw only
    mid: XY | None = None  # a draw along an arc: a point on it
    aperture: Aperture | None = None
    ring: tuple[XY, ...] = ()  # region only
    net: str | None = None  # None: the file does not say. "": it has no net
    pin: tuple[str, str, str] | None = None  # part, pin number, pin name
    role: str = ""  # what the file calls it, e.g. ViaPad

    def shape(self) -> BaseGeometry:
        """The outline of a stamp or an area. Lines are handled by the caller."""
        if self.kind == "region":
            return polygon_from_ring(self.ring)
        return affinity.translate(self.aperture.shape, *self.at)


@dataclass
class Image:
    objects: list[Drawn] = field(default_factory=list)
    attributes: dict[str, tuple[str, ...]] = field(default_factory=dict)  # about the whole file
    negative: bool = False  # what is drawn is where there is NO copper
    warnings: list[str] = field(default_factory=list)


# A comment comes first, because Eagle writes a % inside its comments.
_WORD = re.compile(r"\s*(?:(G0?4(?!\d)[^*]*)\*|%([^%]*)%|([^*%]*)\*)")
_PLAIN = re.compile(r"(?:X([+-]?\d+))?(?:Y([+-]?\d+))?D0?([123])$")
_PART = re.compile(r"([A-Z])([+-]?\d*\.?\d*)")
_FORMAT = re.compile(r"FS([LT]?)([AI]?).*?X(\d)(\d)Y(\d)(\d)")
_ATTRIBUTE_COMMENT = re.compile(r"G0?4\s*#@!\s*%?(T[FAOD].*)", re.DOTALL)
_ESCAPE = re.compile(r"\\u([0-9A-Fa-f]{4})|\\U([0-9A-Fa-f]{8})")


def looks_like_gerber(text: str) -> bool:
    return "%FS" in text or "%ADD" in text


def read_attributes(text: str, limit: int = 20_000) -> dict[str, tuple[str, ...]]:
    """Only the facts about the file itself, without reading all of it."""
    found = {}
    for name, value in re.findall(r"T[FJ]\.?([\w.]+),([^*]*)\*", text[:limit]):
        found.setdefault(name if name.startswith(".") else "." + name, _fields(value))
    return found


def _fields(value: str) -> tuple[str, ...]:
    def character(found: re.Match) -> str:
        code = int(found.group(1) or found.group(2), 16)
        return chr(code) if code <= 0x10FFFF else found.group()

    return tuple(_ESCAPE.sub(character, part) for part in value.split(","))


def parse_gerber(text: str) -> Image:
    return _Reader().read(text)


class _Reader:
    def __init__(self) -> None:
        self.image = Image()
        self.objects = self.image.objects
        self.unit: float | None = None  # mm for one unit of the file
        self.format: tuple[int, int, int, int] | None = None
        self.trailing = False  # True: trailing zeros were left out, the old form
        self.incremental = False
        self.offset = (0.0, 0.0)
        self.at: XY = (0.0, 0.0)
        self.mode = 1  # 1 straight, 2 clockwise, 3 counter-clockwise
        self.quadrant = False  # True: the old G74 arcs of at most 90 degrees
        self.operation = 2
        self.region = False
        self.contour: list[XY] = []
        self.apertures: dict[int, Aperture | list[Drawn]] = {}
        self.aperture: Aperture | list[Drawn] | None = None
        self.macros: dict[str, list[str]] = {}
        self.dark, self.mirror, self.turn, self.scale = True, "N", 0.0, 1.0
        self.for_apertures: dict[str, tuple[str, ...]] = {}
        self.for_objects: dict[str, tuple[str, ...]] = {}
        self.repeat: tuple[int, int, float, float] | None = None
        self.blocks: list[tuple[int, list[Drawn]]] = []
        self._net: str | None = None
        self._pin: tuple[str, str, str] | None = None

    def read(self, text: str) -> Image:
        for found in _WORD.finditer(text):
            comment, extended, word = found.groups()
            if comment is not None:
                self._comment(comment)
                continue
            if extended is not None:
                self._extended(extended)
                continue
            word = word.strip()
            plain = _PLAIN.match(word)
            if plain and self.format and not self.offset[0] and not self.offset[1]:
                x, y, code = plain.groups()
                self.operation = int(code)
                self._operate(x, y, None, None)
            elif word and self._word(word):
                break
        self._end_repeat()
        if self.region:
            self._end_contour()
        return self.image

    # --------------------------------------------------------------------- plain words
    def _comment(self, text: str) -> None:
        attribute = _ATTRIBUTE_COMMENT.match(text)
        if attribute:  # the way to put X2 facts into a file for older programs
            self._attribute(attribute.group(1).strip().rstrip("%"))

    def _word(self, word: str) -> bool:
        """One order. True: the file ends here."""
        word = re.sub(r"\s+", "", word).upper()
        parts = dict.fromkeys("XYIJ")
        code = None
        for letter, number in _PART.findall(word):
            if letter in parts:
                parts[letter] = number
            elif letter == "G" and number:
                self._g(int(number))
            elif letter == "D" and number:
                code = int(number)
            elif letter == "M" and number in ("0", "00", "2", "02", "30"):
                return True
        if code is not None and code >= 10:
            if code not in self.apertures:
                raise GerberError(f"it uses pen D{code}, but never says what that is")
            self.aperture = self.apertures[code]
        elif code in (1, 2, 3):
            self.operation = code
            self._operate(parts["X"], parts["Y"], parts["I"], parts["J"])
        elif any(value for value in parts.values()):
            self._operate(parts["X"], parts["Y"], parts["I"], parts["J"])
        return False

    def _g(self, code: int) -> None:
        if code in (1, 2, 3):
            self.mode = code
        elif code == 36:
            self.region, self.contour = True, []
        elif code == 37:
            self._end_contour()
            self.region = False
        elif code in (74, 75):
            self.quadrant = code == 74
        elif code in (70, 71):
            self.unit = self.unit or (INCH if code == 70 else 1.0)
        elif code in (90, 91):
            self.incremental = code == 91

    def _number(self, text: str, axis: int) -> float:
        if "." in text:
            value = float(text)
        else:
            whole, decimals = self.format[axis], self.format[axis + 1]
            sign = -1 if text.startswith("-") else 1
            digits = text.lstrip("+-") or "0"
            if self.trailing:
                digits = digits.ljust(whole + decimals, "0")
            value = sign * int(digits) / 10**decimals
        return value * (self.unit or INCH)

    def _operate(self, x: str | None, y: str | None, i: str | None, j: str | None) -> None:
        if self.format is None:
            raise GerberError(
                "it does not say how its numbers are written. It may be the old RS-274-D "
                "form. Export it again as RS-274X or X2"
            )
        old = self.at
        new = list(old)
        for axis, text in enumerate((x, y)):
            if text:
                value = self._number(text, 2 * axis)
                new[axis] = old[axis] + value if self.incremental else value + self.offset[axis]
        self.at = new = (new[0], new[1])
        if self.operation == 2:
            if self.region:
                self._end_contour()
        elif self.operation == 1:
            towards = [self._number(t, 2 * a) if t else 0.0 for a, t in enumerate((i, j))]
            self._draw(old, new, towards)
        elif self.region:
            raise GerberError("it stamps a pad in the middle of a filled area")
        else:
            self._flash(new)

    def _draw(self, old: XY, new: XY, towards: list[float]) -> None:
        middles = [None] if self.mode == 1 else self._arc(old, new, *towards)
        if self.region:
            if not self.contour:
                self.contour.append(old)
            if middles == [None]:
                self.contour.append(new)
            else:
                for start, mid, end in middles:
                    self.contour += arc_points(start, mid, end)[1:]
            return
        if not isinstance(self.aperture, Aperture):
            raise GerberError("it draws a line before it chooses a pen")
        for piece in middles:
            start, mid, end = piece or (old, None, new)
            self._add(Drawn("draw", self.dark, start, end, mid, self._sized(self.aperture)))

    def _arc(self, old: XY, new: XY, i: float, j: float) -> list:
        """Start, middle and end of an arc. A full circle becomes two halves."""
        if self.quadrant:
            centre = self._quadrant_centre(old, new, abs(i), abs(j))
        else:
            centre = (old[0] + i, old[1] + j) if i or j else None
        if centre is None:
            return [None]
        first = math.atan2(old[1] - centre[1], old[0] - centre[0])
        last = math.atan2(new[1] - centre[1], new[0] - centre[0])
        sweep = (last - first) % math.tau if self.mode == 3 else -((first - last) % math.tau)
        same = math.dist(old, new) < 1e-6
        if same:
            if self.quadrant:
                return [None]
            sweep = math.tau if self.mode == 3 else -math.tau
        radius = (math.dist(old, centre) + math.dist(new, centre)) / 2

        def on(share: float) -> XY:
            angle = first + sweep * share
            return centre[0] + radius * math.cos(angle), centre[1] + radius * math.sin(angle)

        if abs(sweep) <= math.pi * 1.5:
            return [(old, on(0.5), new)]
        half = on(0.5)
        return [(old, on(0.25), half), (half, on(0.75), new)]

    def _quadrant_centre(self, old: XY, new: XY, i: float, j: float) -> XY | None:
        """Old G74 arcs leave out the signs. The right centre gives a turn of 90 degrees or less."""
        best = None
        for sx in (1, -1):
            for sy in (1, -1):
                cx, cy = old[0] + sx * i, old[1] + sy * j
                first = math.atan2(old[1] - cy, old[0] - cx)
                last = math.atan2(new[1] - cy, new[0] - cx)
                turn = (last - first if self.mode == 3 else first - last) % math.tau
                if turn > math.pi / 2 + 0.02 and turn < math.tau - 0.02:
                    continue
                off = abs(math.dist(old, (cx, cy)) - math.dist(new, (cx, cy)))
                if best is None or off < best[0]:
                    best = (off, (cx, cy))
        return best[1] if best and (i or j) else None

    def _flash(self, at: XY) -> None:
        if self.aperture is None:
            raise GerberError("it stamps a pad before it chooses a pen")
        if isinstance(self.aperture, Aperture):
            self._add(Drawn("flash", self.dark, at, aperture=self._sized(self.aperture)))
            return
        for piece in self.aperture:  # a block: a small drawing that is used as a stamp
            moved = _placed(piece, at, self.mirror, self.turn, self.scale)
            self._keep(replace(moved, dark=moved.dark == self.dark,
                               net=moved.net if moved.net is not None else self._net,
                               pin=moved.pin or self._pin))

    def _sized(self, aperture: Aperture) -> Aperture:
        if self.mirror == "N" and not self.turn and self.scale == 1:
            return aperture
        shape = _turned(aperture.shape, self.mirror, self.turn, self.scale)
        size = (aperture.size[0] * self.scale, aperture.size[1] * self.scale)
        if aperture.kind == "circle":
            return replace(aperture, shape=shape, size=size)
        if self.turn % 90 == 0 and aperture.kind in ("rect", "oval"):
            return replace(aperture, shape=shape, size=size[::-1] if self.turn % 180 else size)
        return replace(from_shape(shape), attributes=aperture.attributes)

    def _end_contour(self) -> None:
        if len(self.contour) >= 3:
            role = self.for_apertures.get(".AperFunction", ("",))[0]
            self._add(Drawn("region", self.dark, self.contour[0], ring=tuple(self.contour),
                            role=role))
        self.contour = []

    def _add(self, drawn: Drawn) -> None:
        role = drawn.role
        if drawn.aperture is not None:
            role = drawn.aperture.attributes.get(".AperFunction", ("",))[0]
        self._keep(replace(drawn, net=self._net, pin=self._pin, role=role))

    def _keep(self, drawn: Drawn) -> None:
        """Store it. Y is turned over at the very end, when no block is open any more."""
        if len(self.objects) >= MOST_OBJECTS:
            raise GerberError("it draws too many things")
        open_block = self.blocks or self.repeat
        self.objects.append(drawn if open_block else _y_down(drawn))

    # --------------------------------------------------------------------- %...% words
    def _extended(self, text: str) -> None:
        if text.lstrip().startswith("AM"):
            name, *body = text.strip()[2:].split("*")
            self.macros[name.strip()] = [
                line.strip() if line.strip().startswith("0 ") else re.sub(r"\s+", "", line)
                for line in body
            ]
            return
        for word in text.split("*"):
            word = word.strip()
            if word:
                self._command(word)

    def _command(self, word: str) -> None:
        code = word[:2].upper()
        rest = word[2:].strip()
        if code == "FS":
            found = _FORMAT.match(word.upper().replace(" ", ""))
            if not found:
                raise GerberError(f'its number format "{word}" is not known')
            self.trailing = found.group(1) == "T"
            self.incremental = found.group(2) == "I"
            self.format = tuple(int(n) for n in found.groups()[2:])
        elif code == "MO":
            self.unit = INCH if rest.upper().startswith("IN") else 1.0
        elif code == "AD":
            self._define(rest)
        elif code in ("TF", "TA", "TO", "TD"):
            self._attribute(word)
        elif code == "LP":
            self.dark = not rest.upper().startswith("C")
        elif code == "LM":
            self.mirror = rest.upper() or "N"
        elif code == "LR":
            self.turn = float(rest or 0)
        elif code == "LS":
            self.scale = float(rest or 1)
        elif code == "SR":
            self._end_repeat()
            values = {letter: float(n or 0) for letter, n in _PART.findall(rest.upper())}
            nx, ny = int(values.get("X", 1)), int(values.get("Y", 1))
            if nx * ny > 1:
                mm = self.unit or INCH
                self.repeat = (nx, ny, values.get("I", 0) * mm, values.get("J", 0) * mm)
                self.objects = []
        elif code == "AB":
            self._block(rest)
        elif code == "IP":
            self.image.negative = rest.upper().startswith("NEG")
        elif code == "OF":
            values = {letter: float(n or 0) for letter, n in _PART.findall(rest.upper())}
            mm = self.unit or INCH
            self.offset = (values.get("A", 0) * mm, values.get("B", 0) * mm)
        elif (code == "MI" and re.search(r"[AB]1", rest)) or (
            code == "SF" and any(float(n) != 1 for n in re.findall(r"[AB]([\d.]+)", rest))
        ) or (code == "IR" and rest.strip("0")) or (code == "AS" and rest.upper() == "AYBX"):
            raise GerberError(f"it uses the old order {word}, which PCBSense does not know")
        # IN, LN and others are names and notes. They change nothing.

    def _define(self, text: str) -> None:
        found = re.match(r"D(\d+)\s*([^,]+)(?:,(.*))?$", text, re.DOTALL)
        if not found:
            raise GerberError(f'it describes a pen that cannot be read: "{text[:40]}"')
        number, name, rest = int(found.group(1)), found.group(2).strip(), found.group(3) or ""
        mm = self.unit or INCH
        try:
            numbers = [float(n) for n in re.split(r"[Xx]", rest.replace(" ", "")) if n]
            if name in self.macros:
                aperture = from_shape(macro(self.macros[name], numbers, mm))
            elif name in ("C", "R", "O", "P"):
                fixed = (1, 2) if name == "P" else ()  # corners and angle are not lengths
                aperture = standard(
                    name, [n if i in fixed else n * mm for i, n in enumerate(numbers)]
                )
            else:
                raise ApertureError(f'there is no macro called "{name}"')
        except (ApertureError, ValueError) as error:
            raise GerberError(f"pen D{number} cannot be read: {error}") from None
        self.apertures[number] = replace(aperture, attributes=dict(self.for_apertures))

    def _attribute(self, word: str) -> None:
        code, (name, *values) = word[:2], _fields(word[2:].strip()) or ("",)
        if code == "TD":
            kept = [self.for_apertures, self.for_objects]
            for attributes in kept:
                if name:
                    attributes.pop(name, None)
                else:
                    attributes.clear()
        else:
            target = {"TF": self.image.attributes, "TA": self.for_apertures,
                      "TO": self.for_objects}[code]
            target[name] = tuple(values)
        net = self.for_objects.get(".N")
        self._net = None if net is None else ("" if net == ("N/C",) else ",".join(net))
        pin = self.for_objects.get(".P")
        self._pin = (*pin, "", "", "")[:3] if pin and pin[0] else None

    # --------------------------------------------------------------------- repeats, blocks
    def _end_repeat(self) -> None:
        if self.repeat is None:
            return
        nx, ny, dx, dy = self.repeat
        pieces, self.repeat = self.objects, None
        self.objects = self.blocks[-1][1] if self.blocks else self.image.objects
        for column in range(nx):
            for row in range(ny):
                for piece in pieces:
                    self._keep(_placed(piece, (column * dx, row * dy)))

    def _block(self, text: str) -> None:
        self._end_repeat()
        if text:
            self.objects = []
            self.blocks.append((int(text.upper().lstrip("D")), self.objects))
        elif self.blocks:
            number, pieces = self.blocks.pop()
            self.apertures[number] = pieces
            self.objects = self.blocks[-1][1] if self.blocks else self.image.objects


def _turned(shape: BaseGeometry, mirror: str, turn: float, scale: float) -> BaseGeometry:
    x, y = (-scale if "X" in mirror else scale), (-scale if "Y" in mirror else scale)
    shape = affinity.scale(shape, x, y, origin=(0, 0))
    return affinity.rotate(shape, turn, origin=(0, 0)) if turn else shape


def _placed(
    drawn: Drawn, by: XY, mirror: str = "N", turn: float = 0.0, scale: float = 1.0
) -> Drawn:
    """The same thing somewhere else: first mirrored, then turned, then moved."""
    plain = mirror == "N" and not turn and scale == 1
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))

    def move(point: XY) -> XY:
        x, y = point
        if not plain:
            x, y = (-x if "X" in mirror else x) * scale, (-y if "Y" in mirror else y) * scale
            x, y = x * c - y * s, x * s + y * c
        return x + by[0], y + by[1]

    aperture = drawn.aperture
    if aperture is not None and not plain:
        aperture = replace(
            from_shape(_turned(aperture.shape, mirror, turn, scale)),
            attributes=aperture.attributes,
        )
    return replace(
        drawn, at=move(drawn.at), end=move(drawn.end),
        mid=move(drawn.mid) if drawn.mid else None, aperture=aperture,
        ring=tuple(move(p) for p in drawn.ring),
    )


_flipped: dict[int, tuple[Aperture, Aperture]] = {}


def _y_down(drawn: Drawn) -> Drawn:
    aperture = drawn.aperture
    if aperture is not None and aperture.kind == "other":
        known = _flipped.get(id(aperture))
        if known is None or known[0] is not aperture:
            if len(_flipped) > 5000:
                _flipped.clear()
            turned = affinity.scale(aperture.shape, 1, -1, origin=(0, 0))
            known = _flipped[id(aperture)] = (aperture, replace(aperture, shape=turned))
        aperture = known[1]
    return replace(
        drawn, at=(drawn.at[0], -drawn.at[1]), end=(drawn.end[0], -drawn.end[1]),
        mid=(drawn.mid[0], -drawn.mid[1]) if drawn.mid else None, aperture=aperture,
        ring=tuple((x, -y) for x, y in drawn.ring),
    )
