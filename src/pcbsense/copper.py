"""Builds the copper shapes of a board, one layer at a time, only when asked."""

from __future__ import annotations

from collections.abc import Callable
from functools import cached_property

import shapely
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from pcbsense.geometry import (
    arc_points,
    outline_from_paths,
    pad_shape,
    polygon_from_ring,
    polygons_only,
)
from pcbsense.model import Board, Track

NetTest = Callable[[str], bool]


def track_line(track: Track) -> LineString:
    if track.mid is None:
        return LineString([track.start, track.end])
    return LineString(arc_points(track.start, track.mid, track.end))


class Copper:
    def __init__(self, board: Board) -> None:
        self.board = board

    @cached_property
    def outline(self) -> BaseGeometry:
        """The board shape. Falls back to a box around everything if the edge is open."""
        found = outline_from_paths(self.board.edge_paths)
        if found is not None:
            return found
        points = [p for path in self.board.edge_paths for p in path]
        points += [p for t in self.board.tracks for p in (t.start, t.end)]
        points += [p for z in self.board.zones for p in z.outline]
        points += [pad.at for pad in self.board.pads]
        if len(points) < 2:
            return Polygon()
        xs, ys = zip(*points, strict=True)
        return box(min(xs), min(ys), max(xs), max(ys))

    @cached_property
    def outline_is_exact(self) -> bool:
        return outline_from_paths(self.board.edge_paths) is not None

    def fills(self, layer: str, wanted: NetTest) -> BaseGeometry:
        """Filled zone copper (and drawn copper areas) on one layer."""
        shapes = [
            polygon_from_ring(fill.points)
            for zone in self.board.zones for fill in zone.fills
            if fill.layer == layer and wanted(fill.net)
        ]
        shapes += [
            Polygon(shape.points, shape.holes) if shape.holes else polygon_from_ring(shape.points)
            for shape in self.board.copper_shapes
            if shape.layer == layer and wanted(shape.net)
        ]
        return polygons_only(shapely.union_all(shapes)) if shapes else Polygon()

    def routed(self, layer: str, wanted: NetTest) -> BaseGeometry:
        """Tracks, vias and pads on one layer."""
        shapes: list[BaseGeometry] = [
            track_line(t).buffer(t.width / 2, quad_segs=4)
            for t in self.board.tracks if t.layer == layer and wanted(t.net)
        ]
        shapes += [
            Point(v.at).buffer(v.size / 2, quad_segs=4)
            for v in self.board.vias if layer in v.layers and wanted(v.net)
        ]
        shapes += [
            pad_shape(p.at, p.size, p.shape, p.angle)
            for p in self.board.pads if layer in p.layers and wanted(p.net)
        ]
        return polygons_only(shapely.union_all(shapes)) if shapes else Polygon()
