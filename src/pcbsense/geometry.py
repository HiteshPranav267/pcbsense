"""Geometry helpers. Everything here is plain maths on millimetre coordinates."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry

XY = tuple[float, float]

ARC_TOLERANCE_MM = 0.005  # largest distance between a real arc and our straight pieces


def rotate(x: float, y: float, degrees: float) -> XY:
    """Rotate like KiCad: positive is counter-clockwise on screen, with Y pointing down."""
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    return x * c + y * s, -x * s + y * c


def arc_points(start: XY, mid: XY, end: XY, tolerance: float = ARC_TOLERANCE_MM) -> list[XY]:
    """Turn an arc through three points into short straight pieces."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:  # the three points are on one line
        return [start, mid, end]
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    radius = math.hypot(ax - ux, ay - uy)
    first = math.atan2(ay - uy, ax - ux)
    middle = (math.atan2(by - uy, bx - ux) - first) % math.tau
    sweep = (math.atan2(cy - uy, cx - ux) - first) % math.tau
    if middle > sweep:  # the mid point is on the other side, so go the other way round
        sweep -= math.tau
    # A chord that spans angle t is r*(1 - cos(t/2)) away from its arc.
    step = 2 * math.acos(max(0.0, 1 - tolerance / radius)) if radius > tolerance else math.pi / 4
    count = max(2, min(720, math.ceil(abs(sweep) / step)))
    inner = [
        (ux + radius * math.cos(first + sweep * i / count),
         uy + radius * math.sin(first + sweep * i / count))
        for i in range(1, count)
    ]
    return [start, *inner, end]


def circle_points(centre: XY, radius: float) -> list[XY]:
    x, y = centre
    half = arc_points((x - radius, y), (x, y - radius), (x + radius, y))
    other = arc_points((x + radius, y), (x, y + radius), (x - radius, y))
    return [*half, *other[1:]]


def signed_area(points: Sequence[XY]) -> float:
    total = 0.0
    for i, (x1, y1) in enumerate(points):
        x0, y0 = points[i - 1]
        total += x0 * y1 - x1 * y0
    return total / 2


def polygon_from_ring(points: Sequence[XY]) -> BaseGeometry:
    """Build a clean shape from a KiCad fill outline.

    KiCad has no separate list of holes. It cuts a zero-width slit from the outer edge
    to each hole, so one line traces everything. That ring touches itself, which shapely
    calls invalid. Repairing it turns the slits back into proper holes.

    The shoelace area of the original ring already equals "outer minus holes", so it is
    used to choose the repair that kept the right copper.
    """
    if len(points) < 3:
        return Polygon()
    raw = Polygon(points)
    if raw.is_valid:
        return raw
    expected = abs(signed_area(points))
    first = polygons_only(raw.buffer(0))
    if abs(first.area - expected) <= max(0.001, 0.001 * expected):
        return first
    second = polygons_only(shapely.make_valid(raw))
    return min((first, second), key=lambda shape: abs(shape.area - expected))


def polygons_only(shape: BaseGeometry) -> BaseGeometry:
    """Drop stray points and lines that a geometry operation can leave behind."""
    if isinstance(shape, Polygon | MultiPolygon):
        return shape
    parts = [p for p in shapely.get_parts(shape) if isinstance(p, Polygon | MultiPolygon)]
    return shapely.union_all(parts) if parts else Polygon()


def lines_only(shape: BaseGeometry) -> list[LineString]:
    return [
        p for p in shapely.get_parts(shape, return_index=False)
        if isinstance(p, LineString) and p.length > 1e-6
    ]


def polygon_parts(shape: BaseGeometry) -> list[Polygon]:
    return [p for p in shapely.get_parts(shape) if isinstance(p, Polygon) and not p.is_empty]


def pad_shape(at: XY, size: XY, shape: str, angle: float) -> BaseGeometry:
    """Outline of a pad. Rounded and custom pads are treated as their bounding rectangle."""
    w, h = size
    if shape == "circle":
        return Point(at).buffer(w / 2)
    if shape == "oval":
        r = min(w, h) / 2
        dx, dy = max(0.0, w / 2 - r), max(0.0, h / 2 - r)
        ends = [rotate(-dx, -dy, angle), rotate(dx, dy, angle)]
        line = [(at[0] + x, at[1] + y) for x, y in ends]
        return (Point(at) if line[0] == line[1] else LineString(line)).buffer(r)
    corners = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    turned = [rotate(x, y, angle) for x, y in corners]
    return Polygon([(at[0] + x, at[1] + y) for x, y in turned])


def outline_from_paths(paths: Iterable[Sequence[XY]], snap: float = 0.01) -> BaseGeometry | None:
    """Join board-edge drawings into a filled shape, or None if they do not close.

    End points are rounded to `snap` mm because hand-drawn edges often miss by a hair.
    """
    lines = []
    for path in paths:
        rounded = [(round(x / snap) * snap, round(y / snap) * snap) for x, y in path]
        cleaned = [p for i, p in enumerate(rounded) if i == 0 or p != rounded[i - 1]]
        if len(cleaned) >= 2:
            lines.append(LineString(cleaned))
    if not lines:
        return None
    faces = polygon_parts(shapely.polygonize([shapely.union_all(lines)]))
    if not faces:
        return None
    # Outlines that nothing else surrounds are boards. Shapes inside them are cut-outs.
    shells = [Polygon(face.exterior) for face in faces]
    outer = [
        s for i, s in enumerate(shells)
        if not any(i != j and o.area > s.area and o.contains(s.representative_point())
                   for j, o in enumerate(shells))
    ]
    holes = [
        s for s in shells
        if any(o.area > s.area and o.contains(s.representative_point()) for o in outer)
    ]
    board = shapely.union_all(outer)
    return polygons_only(board.difference(shapely.union_all(holes))) if holes else board
