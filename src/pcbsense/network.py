"""Turns the copper of one net into a resistor network and works out the current in it.

Every piece of track is a resistor, and so is every via. Copper zones are cut into
small squares. Pads join what touches them. With the source held at 0 V and a known current
taken out at each load, Kirchhoff's current law gives one equation for every joint:

    sum over the neighbours of (v_here - v_there) / R = current flowing in

Solving them gives the voltage at every joint, and from that the current in every track.
"""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import substring

from pcbsense.copper import Copper, track_line
from pcbsense.geometry import lines_only, pad_shape
from pcbsense.model import Board, Pad
from pcbsense.physics.power import track_resistance_ohm, via_resistance_ohm

TOUCH_MM = 0.001
# The size of the squares that a zone is cut into. 0.25 mm is KiCad's default for the thinnest
# copper in a zone. Big zones get larger squares, so that there are at most MOST_CELLS.
FINEST_GRID_MM = 0.25
MOST_CELLS = 40_000
PLATING_MM = 0.025  # copper on the wall of a via, the usual value


@dataclass(frozen=True)
class Piece:
    """A resistor between two joints."""

    a: int
    b: int
    ohms: float
    kind: str  # track, via or area
    layer: str = ""
    width: float = 0.0
    line: LineString | None = None
    length: float = 0.0


@dataclass
class Solution:
    """Volts below the source at every joint, and the pieces with the current in each."""

    pieces: list[Piece]
    volts: np.ndarray
    reached: np.ndarray

    def amps(self, piece: Piece) -> float:
        return abs(self.volts[piece.a] - self.volts[piece.b]) / piece.ohms


class NetCopper:
    """All the copper of one net. `thickness` gives the copper of a layer in mm."""

    def __init__(self, board: Board, net: str, thickness: Callable[[str], float]) -> None:
        self.board, self.net, self.thickness = board, net, thickness
        self._parent: list[int] = []
        self._raw: list[Piece] = []
        self._contacts: dict[str, list[tuple[BaseGeometry, int]]] = defaultdict(list)
        self._sheets: dict[str, _Sheet] = {}
        self._pads: list[tuple[Pad, int]] = []
        self._add_pads_and_vias()
        self._add_zones()
        for layer in board.copper_layers:
            self._add_tracks(layer)
        self.pieces = [
            replace(p, a=a, b=b)
            for p in self._raw if (a := self._find(p.a)) != (b := self._find(p.b))
        ]

    def pads_of(self, ref: str) -> list[int]:
        """The joints at this part's pins on the net."""
        return sorted({self._find(node) for pad, node in self._pads if pad.footprint == ref})

    # ---------------------------------------------------------------- joints
    def _node(self) -> int:
        self._parent.append(len(self._parent))
        return len(self._parent) - 1

    def _find(self, node: int) -> int:
        while self._parent[node] != node:
            self._parent[node] = self._parent[self._parent[node]]
            node = self._parent[node]
        return node

    def _join(self, a: int, b: int) -> None:
        a, b = self._find(a), self._find(b)
        if a != b:
            self._parent[max(a, b)] = min(a, b)

    # ---------------------------------------------------------------- copper
    def _add_pads_and_vias(self) -> None:
        for pad in self.board.pads:
            if pad.net != self.net or min(pad.size) <= 0:
                continue
            node = self._node()  # one joint: the pin and its solder fill the hole
            self._pads.append((pad, node))
            shape = pad_shape(pad.at, pad.size, pad.shape, pad.angle)
            for layer in pad.layers:
                self._contacts[layer].append((shape, node))
        depth = layer_depths(self.board)
        for via in self.board.vias:
            if via.net != self.net or via.size <= 0:
                continue
            shape, before = Point(via.at).buffer(via.size / 2), None
            for layer in via.layers:
                node = self._node()
                self._contacts[layer].append((shape, node))
                if before is not None and via.drill > 0:
                    length = max(depth[layer] - depth[before[0]], TOUCH_MM)
                    ohms = via_resistance_ohm(length, via.drill, PLATING_MM)
                    self._raw.append(Piece(before[1], node, ohms, "via", length=length))
                before = (layer, node)
        for contacts in self._contacts.values():
            shapes = [shape for shape, _ in contacts]
            for i, j in shapely.STRtree(shapes).query(shapes, predicate="intersects").T:
                if i < j:
                    self._join(contacts[i][1], contacts[j][1])

    def _areas(self) -> Iterator[tuple[str, BaseGeometry]]:
        """The filled copper of this net on each layer that has some."""
        # Teardrops only thicken a track where it meets its pad. The track is there as well.
        plain = Board(
            self.board.path, 0, "", None, self.board.copper_layers, [],
            zones=[z for z in self.board.zones if z.net == self.net and not z.is_teardrop],
            copper_shapes=self.board.copper_shapes,
        )
        for layer in self.board.copper_layers:
            shape = Copper(plain).fills(layer, lambda net: net == self.net)
            if not shape.is_empty:
                yield layer, shape

    def _add_zones(self) -> None:
        for layer, shape in self._areas():
            sheet = _Sheet(shape, self._node)
            self._sheets[layer] = sheet
            # Current crossing a square of copper meets the same resistance, whatever its size.
            ohms = track_resistance_ohm(1, 1, self.thickness(layer))
            self._raw += [
                Piece(a, b, ohms / share, "area", layer) for a, b, share in sheet.links
            ]
            for contact, node in self._contacts[layer]:
                self._attach(node, contact, layer)

    def _attach(self, node: int, contact: BaseGeometry, layer: str) -> None:
        under, beside = self._sheets[layer].touching(contact)
        for other in under:
            self._join(node, other)
        # From the edge of the pad to the middle of the next cell is about half a square.
        ohms = track_resistance_ohm(0.5, 1, self.thickness(layer))
        self._raw += [Piece(node, other, ohms, "area", layer) for other in beside]

    def _add_tracks(self, layer: str) -> None:
        tracks = [t for t in self.board.tracks if t.net == self.net and t.layer == layer]
        lines = [(t, track_line(t)) for t in tracks if t.width > 0]
        lines = [(t, line) for t, line in lines if line.length > TOUCH_MM]
        if not lines:
            return
        ends = [(self._node(), self._node()) for _ in lines]
        cuts: list[list[tuple[float, int]]] = [
            [(0.0, start), (line.length, end)]
            for (start, end), (_, line) in zip(ends, lines, strict=True)
        ]
        self._join_tracks(lines, ends, cuts)

        # Inside a pad, a via or a zone the track is not a resistor of its own.
        covered: list[list[tuple[float, float]]] = [[] for _ in lines]
        contacts = self._contacts[layer]
        if contacts:
            tree = shapely.STRtree([shape for shape, _ in contacts])
            for i, (track, line) in enumerate(lines):
                for j in tree.query(line, predicate="dwithin", distance=track.width / 2):
                    shape, node = contacts[j]
                    stretches = _inside(line, shape)
                    if not stretches:  # only the edges overlap: joined at the closest point
                        at = line.project(shapely.shortest_line(line, shape).interpolate(0))
                        cuts[i].append((at, node))
                    for a, b in stretches:
                        cuts[i] += [(a, node), (b, node)]
                        for at, other in cuts[i]:
                            if a - TOUCH_MM <= at <= b + TOUCH_MM:
                                self._join(other, node)
                        covered[i].append((a, b))
        sheet = self._sheets.get(layer)
        if sheet is not None:
            for i, (track, line) in enumerate(lines):
                for a, b in _inside(line, sheet.shape):
                    cuts[i] += [(a, self._node()), (b, self._node())]
                    for at, node in cuts[i]:
                        if a - TOUCH_MM <= at <= b + TOUCH_MM:
                            place = line.interpolate(at).buffer(track.width / 2)
                            self._attach(node, place, layer)
                    covered[i].append((a, b))

        thickness = self.thickness(layer)
        for i, (track, line) in enumerate(lines):
            ordered = sorted(cuts[i])
            for (a, start), (b, end) in itertools.pairwise(ordered):
                if b - a <= TOUCH_MM:
                    self._join(start, end)
                elif not any(low - TOUCH_MM <= a and b <= high + TOUCH_MM
                             for low, high in covered[i]):
                    self._raw.append(Piece(
                        start, end, track_resistance_ohm(b - a, track.width, thickness),
                        "track", layer, track.width, substring(line, a, b), b - a,
                    ))

    def _join_tracks(self, lines: list, ends: list, cuts: list) -> None:
        """Tracks join wherever their copper overlaps: at an end, at a crossing or at an edge."""
        tree = shapely.STRtree([line for _, line in lines])
        widest = max(track.width for track, _ in lines)
        for i, (track, line) in enumerate(lines):
            reach = (track.width + widest) / 2
            for j in tree.query(line, predicate="dwithin", distance=reach):
                other_track, other = lines[j]
                if j <= i or line.distance(other) > (track.width + other_track.width) / 2:
                    continue
                found = [
                    *self._ends_on(ends[i], line, other, other_track.width, cuts[j]),
                    *self._ends_on(ends[j], other, line, track.width, cuts[i]),
                ]
                if found:
                    continue
                places = [p for p in shapely.get_parts(line.intersection(other))
                          if isinstance(p, Point)]
                for place in places or [shapely.shortest_line(line, other).interpolate(0)]:
                    node = self._node()
                    cuts[i].append((line.project(place), node))
                    cuts[j].append((other.project(place), node))

    @staticmethod
    def _ends_on(nodes: tuple[int, int], line: LineString, other: LineString, width: float,
                 cuts: list) -> list[int]:
        """Ends of `line` that lie on the other track. Each one becomes a joint there."""
        found = []
        for node, end in zip(nodes, (line.coords[0], line.coords[-1]), strict=True):
            if other.distance(Point(end)) <= width / 2 + TOUCH_MM:
                cuts.append((other.project(Point(end)), node))
                found.append(node)
        return found

    # ---------------------------------------------------------------- current
    def solve(self, source: list[int], loads: list[tuple[int, float]]) -> Solution:
        """`loads` are joints and the amps they take. The source pins count as one joint."""
        a = np.array([p.a for p in self.pieces], dtype=int)
        b = np.array([p.b for p in self.pieces], dtype=int)
        siemens = np.array([1 / p.ohms for p in self.pieces])
        size = len(self._parent)
        reached = np.zeros(size, dtype=bool)
        reached[source] = True
        neighbours: dict[int, list[int]] = defaultdict(list)
        for p in self.pieces:
            neighbours[p.a].append(p.b)
            neighbours[p.b].append(p.a)
        waiting = list(source)
        while waiting:
            for node in neighbours[waiting.pop()]:
                if not reached[node]:
                    reached[node] = True
                    waiting.append(node)
        current = np.zeros(size)
        for node, amps in loads:
            if reached[node]:
                current[node] += amps
        free = reached.copy()
        free[source] = False
        return Solution(self.pieces, _solve(a, b, siemens, current, free), reached)


def _solve(
    a: np.ndarray, b: np.ndarray, siemens: np.ndarray, current: np.ndarray, free: np.ndarray
) -> np.ndarray:
    """Conjugate gradient: small steps towards the answer, without storing a big matrix."""
    size = len(current)
    volts = np.zeros(size)
    if not len(a) or not (current * free).any():
        return volts

    def flows(v: np.ndarray) -> np.ndarray:
        through = (v[a] - v[b]) * siemens
        total = np.bincount(a, through, size) - np.bincount(b, through, size)
        return total * free

    diagonal = np.bincount(a, siemens, size) + np.bincount(b, siemens, size)
    scale = np.where(free, 1 / np.where(diagonal > 0, diagonal, 1), 0)
    rest = current * free
    goal = 1e-9 * np.linalg.norm(rest)
    step = scale * rest
    strength = rest @ step
    for _ in range(20 * int(math.sqrt(size)) + size):
        push = flows(step)
        length = strength / (step @ push)
        volts += length * step
        rest -= length * push
        if np.linalg.norm(rest) <= goal:
            return volts
        better = scale * rest
        strength, before = rest @ better, strength
        step = better + strength / before * step
    raise ArithmeticError("The currents could not be worked out")


class _Sheet:
    """A copper area cut into square cells. Each cell with copper in it is one joint.

    A cell at the edge keeps the exact shape of its copper, and becomes two joints if a slit
    runs through it. So a thin spoke stays connected, and a thin slit stays open. The current
    between two cells passes through the copper on their common side.
    """

    def __init__(self, shape: BaseGeometry, new_node: Callable[[], int]) -> None:
        self.shape = shape
        x1, y1, x2, y2 = shape.bounds
        self.step = max(FINEST_GRID_MM, math.sqrt((x2 - x1) * (y2 - y1) / MOST_CELLS))
        self.x, self.y = x1, y1
        columns = max(1, math.ceil((x2 - x1) / self.step - 1e-6))
        rows = max(1, math.ceil((y2 - y1) / self.step - 1e-6))
        full, column, row, shapes = self._cut(columns, rows)
        # First the cells that are all copper, then the pieces at the edges.
        full_row, full_column = np.nonzero(full)
        self.cells = np.concatenate([self._boxes(
            full_column, full_column + 1, full_row, full_row + 1), shapes])
        self.columns = np.concatenate([full_column, column])
        self.rows = np.concatenate([full_row, row])
        first = new_node()
        for _ in range(len(self.cells) - 1):
            new_node()
        self.nodes = first + np.arange(len(self.cells))
        self.tree = shapely.STRtree(self.cells)
        self.links = self._sides(len(full_row), columns)

    def _boxes(self, left, right, top, bottom) -> np.ndarray:
        return shapely.box(self.x + left * self.step, self.y + top * self.step,
                           self.x + right * self.step, self.y + bottom * self.step)

    def _cut(self, columns: int, rows: int):
        """Halve the area again and again, until each piece is a full block or one cell."""
        full = np.zeros((rows, columns), dtype=bool)
        shapes = np.array([self.shape], dtype=object)
        blocks = np.array([[0, columns, 0, rows]])
        done_shapes, done_blocks = [], []
        while len(shapes):
            wide = blocks[:, 1] - blocks[:, 0]
            high = blocks[:, 3] - blocks[:, 2]
            one, two = blocks.copy(), blocks.copy()
            split = wide >= high
            middle_x, middle_y = blocks[:, 0] + wide // 2, blocks[:, 2] + high // 2
            one[split, 1] = two[split, 0] = middle_x[split]
            one[~split, 3] = two[~split, 2] = middle_y[~split]
            single = (wide == 1) & (high == 1)
            one[single] = blocks[single]
            keep = np.concatenate([np.ones(len(one), bool), ~single])
            blocks = np.concatenate([one, two])[keep]
            boxes = self._boxes(*blocks.T)
            shapes = shapely.intersection(np.concatenate([shapes, shapes])[keep], boxes)
            area = shapely.area(shapes)
            some = area > 1e-9
            whole = some & (area > shapely.area(boxes) * (1 - 1e-9))
            for left, right, top, bottom in blocks[whole]:
                full[top:bottom, left:right] = True
            last = (blocks[:, 1] - blocks[:, 0] == 1) & (blocks[:, 3] - blocks[:, 2] == 1)
            ready = some & ~whole & last
            done_shapes.append(shapes[ready])
            done_blocks.append(blocks[ready])
            going = some & ~whole & ~last
            shapes, blocks = shapes[going], blocks[going]
        blocks = np.concatenate(done_blocks)
        pieces, owner = shapely.get_parts(np.concatenate(done_shapes), return_index=True)
        real = shapely.area(pieces) > 1e-9
        pieces, owner = pieces[real], owner[real]
        return full, blocks[owner, 0], blocks[owner, 2], pieces

    def _sides(self, full_count: int, columns: int) -> list[tuple[int, int, float]]:
        """Neighbours, and which part of the side between them is copper (0 to 1)."""
        order = np.lexsort((self.columns, self.rows))
        place = self.rows * columns + self.columns
        sorted_place = place[order]
        edge = np.arange(len(place)) >= full_count
        links: list[tuple[int, int, float]] = []
        for across, down in ((1, 0), (0, 1)):
            goal = place + across + down * columns
            low = np.searchsorted(sorted_place, goal, "left")
            high = np.searchsorted(sorted_place, goal, "right")
            if across:
                high = np.where(self.columns == columns - 1, low, high)
            count = high - low
            a = np.repeat(np.arange(len(place)), count)
            offset = np.arange(len(a)) - np.repeat(np.cumsum(count) - count, count)
            b = order[np.repeat(low, count) + offset]
            share = np.ones(len(a))
            partly = np.flatnonzero(edge[a] | edge[b])
            if len(partly):
                share[partly] = self._common(a[partly], b[partly], bool(across))
            ok = share > 1e-4
            links += zip(self.nodes[a[ok]].tolist(), self.nodes[b[ok]].tolist(),
                         share[ok].tolist(), strict=True)
        return links

    def _common(self, a: np.ndarray, b: np.ndarray, across: bool) -> np.ndarray:
        """Look a hair to each side of the common line, so that rounding does not matter."""
        hair = self.step * 1e-4
        left = self.x + (self.columns[b]) * self.step
        top = self.y + (self.rows[b]) * self.step
        found = []
        for cells, shift in ((a, -hair), (b, hair)):
            x1 = left + shift if across else left
            y1 = top if across else top + shift
            x2 = x1 if across else x1 + self.step
            y2 = y1 + self.step if across else y1
            lines = shapely.linestrings(np.stack(
                [np.stack([x1, y1], -1), np.stack([x2, y2], -1)], axis=1))
            found.append(shapely.intersection(self.cells[cells], lines))
        side = 1 if across else 0
        one, two = (shapely.bounds(lines) for lines in found)
        length = np.minimum(one[:, side + 2], two[:, side + 2]) - np.maximum(
            one[:, side], two[:, side])
        # Copper in several stretches: the shorter total is close enough.
        total = np.minimum(shapely.length(found[0]), shapely.length(found[1]))
        return np.nan_to_num(np.clip(np.minimum(length, total) / self.step, 0, 1))

    def touching(self, contact: BaseGeometry) -> tuple[list[int], list[int]]:
        """Cells under this pad, via or track end, and cells that it only touches."""
        found = self.tree.query(contact, predicate="intersects")
        under = shapely.intersects(contact, shapely.centroid(self.cells[found]))
        return self.nodes[found[under]].tolist(), self.nodes[found[~under]].tolist()


def _inside(line: LineString, shape: BaseGeometry) -> list[tuple[float, float]]:
    """The stretches of a line that lie in a shape, as distances along the line."""
    if shape.covers(line):
        return [(0.0, line.length)]
    result = []
    for part in lines_only(shapely.line_merge(line.intersection(shape))):
        a, b = (line.project(Point(p)) for p in (part.coords[0], part.coords[-1]))
        result.append((min(a, b), max(a, b)))
    return result


def layer_depths(board: Board) -> dict[str, float]:
    """How deep each copper layer lies, in mm. Without a stackup the layers share the board."""
    depth, at = {}, 0.0
    for layer in board.stackup:
        if layer.name in board.copper_layers:
            depth[layer.name] = at
        at += layer.thickness or 0.0
    if len(depth) == len(board.copper_layers) and at > 0:
        return depth
    step = (board.thickness or 1.6) / max(1, len(board.copper_layers) - 1)
    return {layer: i * step for i, layer in enumerate(board.copper_layers)}
