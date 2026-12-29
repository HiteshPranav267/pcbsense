"""Finds the shortest way along the copper of one net, from a pin to the nearest of some pads.

It uses the same joints as the resistor network in `network.py`, with lengths in place of
resistances. A copper area is not cut into squares here: inside it, the way is a straight line.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections import defaultdict
from dataclasses import dataclass, field

import shapely
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from pcbsense.model import Board
from pcbsense.network import NetCopper, Piece


@dataclass
class Way:
    """The way to one pad. `counted` is its length with the part inside copper areas reduced."""

    end: int
    counted: float
    track: float  # mm of track and via
    area: float  # mm inside copper areas
    lines: list[tuple[str, LineString]] = field(default_factory=list)  # layer, line
    widths: set[float] = field(default_factory=set)


@dataclass
class _Area:
    shape: BaseGeometry


class CopperWays(NetCopper):
    def __init__(self, board: Board, net: str, area_factor: float) -> None:
        self._area_factor = area_factor
        # For each copper area: the joints that touch it, and where.
        self._touching: dict[tuple[str, int], list[tuple[int, tuple[float, float]]]] = (
            defaultdict(list)
        )
        self._parts: dict[str, shapely.STRtree] = {}
        super().__init__(board, net, lambda layer: 0.035)
        self._next: dict[int, list[tuple[int, Piece]]] = defaultdict(list)
        for piece in self.pieces:
            self._next[piece.a].append((piece.b, piece))
            self._next[piece.b].append((piece.a, piece))
        self._areas_at: dict[int, list[tuple[tuple[str, int], tuple[float, float]]]] = (
            defaultdict(list)
        )
        for area, contacts in self._touching.items():
            contacts[:] = [(self._find(node), at) for node, at in contacts]
            for node, at in contacts:
                self._areas_at[node].append((area, at))

    def joint(self, pad_index: int) -> int:
        return self._find(self._pads[pad_index][1])

    def _add_zones(self) -> None:
        for layer, shape in self._areas():
            self._sheets[layer] = _Area(shape)
            self._parts[layer] = shapely.STRtree(shapely.get_parts(shape))
            for contact, node in self._contacts[layer]:
                self._attach(node, contact, layer)

    def _attach(self, node: int, contact: BaseGeometry, layer: str) -> None:
        middle = contact.centroid
        for part in self._parts[layer].query(contact, predicate="intersects"):
            self._touching[layer, int(part)].append((node, (middle.x, middle.y)))

    def shortest(self, start: int, goals: set[int]) -> Way | None:
        """Dijkstra's algorithm: always go on from the joint that is nearest so far."""
        best = {start: 0.0}
        came: dict[int, tuple[int, Piece | tuple]] = {}
        done: set[int] = set()
        order = itertools.count()
        waiting = [(0.0, next(order), start)]
        while waiting:
            length, _, node = heapq.heappop(waiting)
            if node in done:
                continue
            done.add(node)
            if node in goals:
                return self._way(start, node, length, came)
            steps = [(other, piece.length, piece) for other, piece in self._next[node]]
            for area, (x, y) in self._areas_at[node]:
                steps += [
                    (other, math.hypot(ox - x, oy - y) * self._area_factor,
                     (area[0], (x, y), (ox, oy)))
                    for other, (ox, oy) in self._touching[area] if other not in done
                ]
            for other, step, how in steps:
                if length + step < best.get(other, math.inf):
                    best[other] = length + step
                    came[other] = (node, how)
                    heapq.heappush(waiting, (length + step, next(order), other))
        return None

    @staticmethod
    def _way(start: int, end: int, counted: float, came: dict) -> Way:
        way, node = Way(end, counted, 0.0, 0.0), end
        while node != start:
            node, how = came[node]
            if isinstance(how, Piece):
                way.track += how.length
                if how.line is not None:
                    way.lines.append((how.layer, how.line))
                    way.widths.add(how.width)
            else:
                layer, here, there = how
                way.area += math.dist(here, there)
                if here != there:
                    way.lines.append((layer, LineString([here, there])))
        return way
