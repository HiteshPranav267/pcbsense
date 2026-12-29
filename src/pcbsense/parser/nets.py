"""Finds out which pieces of copper are joined, and what each group is called.

Copper that touches is one net. A plated hole joins the layers it goes through. Names come from
the X2 file itself or from a netlist. A group without any name gets a number, "Net 1" for the
largest one. PCBSense never decides by itself that such a group is ground.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry


@dataclass
class Piece:
    """One piece of copper on one layer."""

    layer: int  # 0 is the top
    shape: BaseGeometry
    net: str | None = None  # None: not known. "": the file says it has no net


class Finder:
    """Finds which shapes touch something, quickly, even with a plane of 100000 corners."""

    def __init__(self, shapes: Sequence[BaseGeometry]) -> None:
        self.shapes = np.empty(len(shapes), dtype=object)
        self.shapes[:] = shapes
        shapely.prepare(self.shapes)  # builds a small index inside every shape
        self.corners = shapely.get_num_coordinates(self.shapes)
        self.tree = shapely.STRtree(self.shapes)

    def touched_by(self, others: Sequence[BaseGeometry]) -> np.ndarray:
        """Pairs (number of the other, number of the shape), in two rows."""
        asked = np.empty(len(others), dtype=object)
        asked[:] = others
        pairs = self.tree.query(asked)  # only the boxes around them
        return pairs[:, shapely.intersects(self.shapes[pairs[1]], asked[pairs[0]])]

    def among_themselves(self) -> np.ndarray:
        a, b = self.tree.query(self.shapes)
        keep = a < b
        a, b = a[keep], b[keep]
        larger = self.corners[a] >= self.corners[b]
        big, small = np.where(larger, a, b), np.where(larger, b, a)
        return np.array([a, b])[:, shapely.intersects(self.shapes[big], self.shapes[small])]


def find_shift(points: np.ndarray, targets: np.ndarray, near: float = 0.03
               ) -> tuple[tuple[float, float], float]:
    """How far `points` have to move so that most of them land on `targets`, and what share does.

    Programs may measure from another zero point in each file. Every pair of a point and a
    target votes for one shift. The right shift gets a vote from nearly every point.
    """
    if len(points) < 5 or len(targets) < 5:
        return (0.0, 0.0), 0.0
    tree = shapely.STRtree(shapely.points(targets))
    sample = points[:: max(1, len(points) // 300)]

    def share(shift: np.ndarray) -> float:
        hits = tree.query(shapely.points(sample + shift), predicate="dwithin", distance=near)
        return len(np.unique(hits[0])) / len(sample)

    voters = sample[:: max(1, len(sample) // 60)]
    votes = (targets[None, :, :] - voters[:, None, :]).reshape(-1, 2)
    grid, count = np.unique(np.round(votes / 0.05).astype(np.int64), axis=0, return_counts=True)
    best: list[tuple[float, np.ndarray]] = []
    for i in np.argsort(-count)[:12]:
        close = votes[(np.abs(votes - grid[i] * 0.05) < 0.06).all(axis=1)]
        shift = np.median(close, axis=0)
        best.append((share(shift), shift))
    best.sort(key=lambda item: -item[0])
    top = best[0]
    # A row of equal pins fits nearly as well when it is moved by one pin. Then nothing is sure.
    rival = max((s for s, shift in best[1:] if np.abs(shift - top[1]).max() > 0.1), default=0.0)
    if rival > 0.9 * top[0]:
        return (0.0, 0.0), 0.0
    return (float(top[1][0]), float(top[1][1])), top[0]


def touching(pieces: Sequence[Piece], barrels: Sequence[tuple[BaseGeometry, range]]
             ) -> list[tuple[int, int]]:
    """Pairs of pieces that are joined. `barrels` are the plated holes and their layers."""
    by_layer: dict[int, list[int]] = defaultdict(list)
    for i, piece in enumerate(pieces):
        by_layer[piece.layer].append(i)
    pairs: list[tuple[int, int]] = []
    joined_by: dict[int, list[int]] = defaultdict(list)
    for layer, members in by_layer.items():
        finder = Finder([pieces[i].shape for i in members])
        pairs += [(members[i], members[j]) for i, j in finder.among_themselves().T]
        wanted = [n for n, (_, span) in enumerate(barrels) if layer in span]
        for n, i in finder.touched_by([barrels[n][0] for n in wanted]).T if wanted else ():
            joined_by[wanted[n]].append(members[i])
    for members in joined_by.values():
        pairs += [(members[0], other) for other in members[1:]]
    return pairs


LETTERS_MM2 = 50.0  # loose copper without a pad is text or a logo up to this size


def name_nets(pieces: Sequence[Piece], pairs: Sequence[tuple[int, int]], pads: Sequence[bool]
              ) -> tuple[list[str], set[str], list[tuple[str, ...]]]:
    """The net of every piece, the names that were made up, and names found on one group.

    `pads` says which pieces are pads. Copper text touches none and gets no net.
    """
    near: list[list[int]] = [[] for _ in pieces]
    for a, b in pairs:
        near[a].append(b)
        near[b].append(a)
    names: list[str | None] = [p.net for p in pieces]
    seen = [False] * len(pieces)
    nameless: list[tuple[float, list[int]]] = []
    mixed: list[tuple[str, ...]] = []
    for start in range(len(pieces)):
        if seen[start]:
            continue
        seen[start] = True
        group, queue = [start], deque([start])
        while queue:
            for other in near[queue.popleft()]:
                if not seen[other]:
                    seen[other] = True
                    group.append(other)
                    queue.append(other)
        known = Counter(pieces[i].net for i in group if pieces[i].net)
        if not known:
            unknown = [i for i in group if pieces[i].net is None]
            area = sum(pieces[i].shape.area for i in unknown)
            if unknown and (area > LETTERS_MM2 or any(pads[i] for i in unknown)):
                nameless.append((area, unknown))
            continue
        if len(known) > 1:
            mixed.append(tuple(sorted(known)))
        # With one name everything gets it. With two, each piece gets the nearest one.
        queue = deque(i for i in group if pieces[i].net)
        while queue:
            here = queue.popleft()
            for other in near[here]:
                if names[other] is None:
                    names[other] = names[here]
                    queue.append(other)
    taken = {name for name in names if name}
    made_up = set()
    number = 0
    for _, group in sorted(nameless, key=lambda item: -item[0]):
        number += 1
        while f"Net {number}" in taken:
            number += 1
        made_up.add(f"Net {number}")
        for i in group:
            names[i] = f"Net {number}"
    return [name or "" for name in names], made_up, mixed
