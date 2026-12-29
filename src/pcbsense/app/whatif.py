"""Tries out a repair on a copy of the board. The board file is never changed.

Two repairs can be tried: taking a track off the ground layer, and a smaller zone clearance.
Both free some space in the plane, so the ground copper there is filled in again.

This is a simple refill, not KiCad's. It is close enough to show whether an idea closes the
gap. The real answer comes from making the change in KiCad, refilling (B) and checking again.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import shapely
from shapely.geometry import Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from pcbsense.config import Config
from pcbsense.copper import Copper, track_line
from pcbsense.geometry import pad_shape, polygon_from_ring, polygon_parts, polygons_only
from pcbsense.model import Board, CopperPolygon, Track, Zone
from pcbsense.nets import is_ground

CORNERS = 6  # straight pieces in a quarter circle. More only costs time


@dataclass(frozen=True)
class WhatIf:
    removed: frozenset[tuple[str, str]] = field(default_factory=frozenset)  # (net, layer)
    clearance: float | None = None

    def __bool__(self) -> bool:
        return bool(self.removed) or self.clearance is not None


def apply(board: Board, config: Config, change: WhatIf) -> Board:
    """A copy of the board with the change made and the ground zones filled again."""
    if not change:
        return board
    gone = [t for t in board.tracks if (t.net, t.layer) in change.removed]
    kept = [t for t in board.tracks if (t.net, t.layer) not in change.removed]
    changed = replace(board, tracks=kept)
    outline = Copper(board).outline
    changed.zones = [
        _refill(zone, changed, config, gone, change.clearance, outline)
        if zone.fills and not zone.is_teardrop and is_ground(zone.net, config.nets) else zone
        for zone in board.zones
    ]
    return changed


def _refill(
    zone: Zone, board: Board, config: Config, gone: list[Track], clearance: float | None,
    outline: BaseGeometry,
) -> Zone:
    fills: list[CopperPolygon] = []
    new_clearance = zone.clearance if clearance is None else clearance
    area = Polygon(zone.outline).buffer(0).intersection(outline)
    for layer in dict.fromkeys(fill.layer for fill in zone.fills):
        old = [fill for fill in zone.fills if fill.layer == layer]
        freed = [
            track_line(t).buffer(t.width / 2 + zone.clearance + zone.min_thickness, CORNERS)
            for t in gone if t.layer == layer
        ]
        if not freed and clearance is None:
            fills += old
            continue
        others = _other_copper(board, config, layer, zone)
        if clearance is not None:
            freed.append(others.buffer(
                zone.clearance + zone.min_thickness, quad_segs=CORNERS
            ))
        keep_out = others.buffer(new_clearance, quad_segs=CORNERS)
        fresh = shapely.union_all(freed).intersection(area).difference(keep_out)
        # Copper narrower than the zone's minimum width is not made.
        half = zone.min_thickness / 2
        fresh = fresh.buffer(-half, quad_segs=CORNERS).buffer(half * 1.01, quad_segs=CORNERS)
        shape = shapely.union_all([polygon_from_ring(f.points) for f in old]).union(fresh)
        if new_clearance > zone.clearance:
            shape = shape.difference(keep_out)
        shape = shape.simplify(0.004)  # every extra corner makes the checks slower
        fills += [
            CopperPolygon(zone.net, layer, tuple(piece.exterior.coords[:-1]))
            for part in polygon_parts(polygons_only(shape)) for piece in _without_holes(part)
        ]
    return replace(zone, fills=tuple(fills))


def _other_copper(board: Board, config: Config, layer: str, zone: Zone) -> BaseGeometry:
    """Everything on this layer that the ground zone has to stay away from."""
    def other(net: str) -> bool:
        return not is_ground(net, config.nets)

    shapes: list[BaseGeometry] = [
        track_line(t).buffer(t.width / 2, quad_segs=CORNERS) for t in board.tracks
        if t.layer == layer and other(t.net)
    ]
    shapes += [
        Point(v.at).buffer(v.size / 2, quad_segs=CORNERS) for v in board.vias
        if layer in v.layers and other(v.net)
    ]
    shapes += [
        pad_shape(p.at, p.size, p.shape, p.angle) for p in board.pads
        if layer in p.layers and other(p.net)
    ]
    shapes.append(Copper(board).fills(layer, lambda net: net != zone.net))
    return shapely.union_all(shapes)


def _without_holes(shape: Polygon) -> list[Polygon]:
    """Cut a shape through its holes, because a stored fill is one plain ring.

    The pieces overlap by a hair, so that joining them again leaves no seam.
    """
    if not shape.interiors:
        return [shape]
    x1, y1, x2, y2 = shape.bounds
    middles = sorted(Polygon(ring).centroid.x for ring in shape.interiors)
    x = middles[len(middles) // 2]
    pieces = []
    for half in (box(x1 - 1, y1 - 1, x + 1e-4, y2 + 1), box(x - 1e-4, y1 - 1, x2 + 1, y2 + 1)):
        for part in polygon_parts(polygons_only(shape.intersection(half))):
            pieces += _without_holes(part)
    return pieces
