"""Tries out a repair on a copy of the board. The board file is never changed.

Three repairs can be tried: taking a track off the ground layer, a smaller zone clearance, and
a wider supply track. The ground copper around the change is filled in again.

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

MIN_CLEARANCE_MM = 0.2  # KiCad's default clearance between two nets
CORNERS = 6  # straight pieces in a quarter circle. More only costs time


@dataclass(frozen=True)
class WhatIf:
    removed: frozenset[tuple[str, str]] = field(default_factory=frozenset)  # (net, layer)
    clearance: float | None = None
    widths: tuple[tuple[str, float], ...] = ()  # (net, no track thinner than this, mm)

    def __bool__(self) -> bool:
        return bool(self.removed or self.widths) or self.clearance is not None


def apply(board: Board, config: Config, change: WhatIf) -> Board:
    """A copy of the board with the change made and the ground zones filled again."""
    if not change:
        return board
    gone = [t for t in board.tracks if (t.net, t.layer) in change.removed]
    kept = [t for t in board.tracks if (t.net, t.layer) not in change.removed]
    widths = dict(change.widths)
    wider = [
        replace(t, width=widths[t.net]) for t in kept if t.width < widths.get(t.net, 0)
    ]
    kept = [t if t.width >= widths.get(t.net, 0) else replace(t, width=widths[t.net])
            for t in kept]
    changed = replace(board, tracks=kept)
    outline = Copper(board).outline
    changed.zones = [
        _refill(zone, changed, config, gone, wider, change.clearance, outline)
        if zone.fills and not zone.is_teardrop and is_ground(zone.net, config.nets) else zone
        for zone in board.zones
    ]
    return changed


def too_close(board: Board, change: WhatIf) -> list[dict]:
    """What a widened track would bump into: other nets that are now nearer than they were
    allowed to be. Zones are left out, because KiCad moves them away when it refills.

    The limit is KiCad's default clearance of 0.2 mm, or less if the board itself is tighter.
    """
    found = []
    for net, width in change.widths:
        hit: dict[str, None] = {}
        others = _others(board, net)
        tree = shapely.STRtree([shape for *_, shape in others])
        for track in board.tracks:
            if track.net != net or track.width >= width:
                continue
            line = track_line(track)
            reach = width / 2 + MIN_CLEARANCE_MM
            for i in tree.query(line, predicate="dwithin", distance=reach):
                other, layers, shape = others[i]
                # Copper that was already this close was allowed before. Only new trouble counts.
                room = min(MIN_CLEARANCE_MM, line.distance(shape) - track.width / 2)
                if track.layer in layers and line.distance(shape) - width / 2 < room - 1e-6:
                    hit[other] = None
        if hit:
            found.append({"net": net, "width": width, "others": list(hit)})
    return found


def _others(board: Board, net: str) -> list[tuple[str, tuple[str, ...], BaseGeometry]]:
    shapes = [
        (t.net, (t.layer,), track_line(t).buffer(t.width / 2, CORNERS))
        for t in board.tracks if t.net != net
    ]
    shapes += [(v.net, v.layers, Point(v.at).buffer(v.size / 2)) for v in board.vias
               if v.net != net]
    return shapes + [
        (p.net or f"pin {p.number} of {p.footprint}", p.layers,
         pad_shape(p.at, p.size, p.shape, p.angle))
        for p in board.pads if p.net != net and min(p.size) > 0
    ]


def _refill(
    zone: Zone, board: Board, config: Config, gone: list[Track], wider: list[Track],
    clearance: float | None, outline: BaseGeometry,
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
        crowd = [
            track_line(t).buffer(t.width / 2 + new_clearance, CORNERS)
            for t in wider if t.layer == layer
        ]
        if not freed and not crowd and clearance is None:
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
        if crowd:
            shape = shape.difference(shapely.union_all(crowd))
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
