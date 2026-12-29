"""The "pens" of a Gerber file. An aperture is a shape that is stamped or dragged over the board.

Follows the Gerber Layer Format Specification, revision 2024.05, by Ucamco: 4.4 (standard
apertures), 4.5 (macros) and 8.2 (older forms that are still found in files).
Shapes are in millimetres around 0, 0. Y points UP here, as in the Gerber file.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from pcbsense.geometry import polygon_from_ring, polygons_only

ROUND = 16  # straight pieces in a quarter circle


class ApertureError(ValueError):
    """The definition cannot be understood."""


@dataclass(frozen=True)
class Aperture:
    shape: BaseGeometry
    kind: str  # circle, rect, oval or other
    size: tuple[float, float]
    attributes: dict[str, tuple[str, ...]] = field(default_factory=dict)


def standard(letter: str, numbers: list[float]) -> Aperture:
    """C circle, R rectangle, O oval (obround), P regular polygon. A hole may follow."""
    count = {"C": 1, "R": 2, "O": 2, "P": 2}[letter]
    if len(numbers) < count or (letter == "P" and not 3 <= round(numbers[1]) <= 12):
        raise ApertureError(f"aperture {letter} has wrong numbers")
    if letter == "C":
        w = h = numbers[0]
        shape, kind = Point(0, 0).buffer(w / 2, ROUND), "circle"
    elif letter == "P":
        w = h = numbers[0]
        turn = numbers[2] if len(numbers) > 2 else 0.0
        shape, kind = _polygon(0, 0, w, round(numbers[1]), turn), "other"
        count = 3
    else:
        w, h = numbers[:2]
        shape, kind = box(-w / 2, -h / 2, w / 2, h / 2), "rect"
        if letter == "O":
            r = min(w, h) / 2
            line = LineString([(-w / 2 + r, -h / 2 + r), (w / 2 - r, h / 2 - r)])
            shape, kind = (line if line.length else Point(0, 0)).buffer(r, ROUND), "oval"
    hole = numbers[count:]
    if len(hole) == 1 and hole[0] > 0:
        shape = shape.difference(Point(0, 0).buffer(hole[0] / 2, ROUND))
    elif len(hole) >= 2 and min(hole[:2]) > 0:
        x, y = hole[0] / 2, hole[1] / 2
        shape = shape.difference(box(-x, -y, x, y))
    return Aperture(shape, kind, (w, h))


def _polygon(x: float, y: float, diameter: float, corners: int, turn: float) -> Polygon:
    steps = [math.radians(turn) + math.tau * i / corners for i in range(corners)]
    return Polygon([
        (x + diameter / 2 * math.cos(a), y + diameter / 2 * math.sin(a)) for a in steps
    ])


# ------------------------------------------------------------------------------- macros
_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*|\.\d+)|\$(\d+)|([-+xX/()]))")


def evaluate(text: str, variables: dict[int, float]) -> float:
    """Work out "$1-2x($3+0.1)". An unknown variable is 0, as the specification says (4.5.4.3)."""
    tokens, at = [], 0
    text = text.strip()
    while at < len(text):
        found = _TOKEN.match(text, at)
        if not found:
            raise ApertureError(f'cannot read "{text}"')
        number, variable, sign = found.groups()
        if number is not None:
            tokens.append(float(number))
        elif variable is not None:
            tokens.append(float(variables.get(int(variable), 0.0)))
        else:
            tokens.append(sign.lower())
        at = found.end()
    tokens.append(None)
    position = 0

    def take() -> float | str | None:
        nonlocal position
        position += 1
        return tokens[position - 1]

    def factor() -> float:
        token = take()
        if token == "-":
            return -factor()
        if token == "+":
            return factor()
        if token == "(":
            value = total()
            if take() != ")":
                raise ApertureError(f'a bracket is not closed in "{text}"')
            return value
        if not isinstance(token, float):
            raise ApertureError(f'cannot read "{text}"')
        return token

    def product() -> float:
        value = factor()
        while tokens[position] in ("x", "/"):
            if take() == "x":
                value *= factor()
            else:
                below = factor()
                if below == 0:
                    raise ApertureError(f'division by zero in "{text}"')
                value /= below
        return value

    def total() -> float:
        value = product()
        while tokens[position] in ("+", "-"):
            value = value + product() if take() == "+" else value - product()
        return value

    result = total()
    if tokens[position] is not None:
        raise ApertureError(f'cannot read "{text}"')
    return result


def macro(body: list[str], given: list[float], scale: float) -> BaseGeometry:
    """Build the shape of a macro. `scale` turns the file's unit into mm.

    The primitives are drawn one after the other. A primitive with exposure 0 rubs out what
    this macro has drawn so far, never copper below it.
    """
    variables = dict(enumerate(given, 1))
    shape: BaseGeometry = Polygon()
    for statement in body:
        statement = statement.strip()
        if not statement or statement == "0" or statement.startswith("0 "):
            continue
        if statement.startswith("$"):
            name, _, expression = statement.partition("=")
            variables[int(name[1:])] = evaluate(expression, variables)
            continue
        code, *rest = statement.split(",")
        values = [evaluate(text, variables) for text in rest if text.strip()]
        try:
            exposed, piece = _primitive(int(code), values)
        except (IndexError, ValueError, ZeroDivisionError):
            raise ApertureError(f'macro part "{statement[:40]}" is not complete') from None
        shape = shape.union(piece) if exposed else shape.difference(piece)
    return affinity.scale(polygons_only(shape), scale, scale, origin=(0, 0))


def _primitive(code: int, v: list[float]) -> tuple[bool, BaseGeometry]:
    exposed, turn = True, 0.0
    if code == 1:
        exposed, piece = v[0] != 0, Point(v[2], v[3]).buffer(v[1] / 2, ROUND)
        turn = v[4] if len(v) > 4 else 0.0
    elif code in (2, 20):
        line = LineString([(v[2], v[3]), (v[4], v[5])])
        exposed, turn = v[0] != 0, v[6]
        piece = line.buffer(v[1] / 2, cap_style="flat") if line.length else Polygon()
    elif code == 21:
        exposed, turn = v[0] != 0, v[5]
        piece = box(v[3] - v[1] / 2, v[4] - v[2] / 2, v[3] + v[1] / 2, v[4] + v[2] / 2)
    elif code == 22:
        exposed, turn = v[0] != 0, v[5]
        piece = box(v[3], v[4], v[3] + v[1], v[4] + v[2])
    elif code == 4:
        count = round(v[1]) + 1
        ring = list(zip(v[2 : 2 + 2 * count : 2], v[3 : 3 + 2 * count : 2], strict=True))
        if len(ring) != count:
            raise IndexError
        exposed, turn = v[0] != 0, v[2 + 2 * count] if len(v) > 2 + 2 * count else 0.0
        piece = polygon_from_ring(ring)
    elif code == 5:
        exposed, piece, turn = v[0] != 0, _polygon(v[2], v[3], v[4], round(v[1]), 0), v[5]
    elif code == 7:
        centre, turn = Point(v[0], v[1]), v[5] if len(v) > 5 else 0.0
        half, reach = v[4] / 2, v[2]
        piece = centre.buffer(v[2] / 2, ROUND).difference(centre.buffer(v[3] / 2, ROUND))
        piece = piece.difference(box(v[0] - reach, v[1] - half, v[0] + reach, v[1] + half))
        piece = piece.difference(box(v[0] - half, v[1] - reach, v[0] + half, v[1] + reach))
    elif code == 6:  # moiré: a target for lining up films, not copper of the circuit
        piece = Polygon()
    else:
        raise ValueError
    return exposed, affinity.rotate(piece, turn, origin=(0, 0)) if turn else piece


def from_shape(shape: BaseGeometry) -> Aperture:
    """An aperture for any shape. A plain one is recognised, so that a pad stays a pad."""
    if shape.is_empty:
        return Aperture(shape, "other", (0.0, 0.0))
    x1, y1, x2, y2 = shape.bounds
    size = (x2 - x1, y2 - y1)
    centred = abs(x1 + x2) < 0.002 and abs(y1 + y2) < 0.002
    round_enough = shapely.hausdorff_distance(
        shape, Point(0, 0).buffer(size[0] / 2, ROUND)
    ) < 0.01 * size[0]
    return Aperture(shape, "circle" if centred and round_enough else "other", size)
