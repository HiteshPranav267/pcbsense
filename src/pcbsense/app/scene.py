"""Turns a board and its results into plain data that the page can draw."""

from __future__ import annotations

from collections import defaultdict

import shapely
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import substring

from pcbsense.config import Config
from pcbsense.copper import Copper, track_line
from pcbsense.geometry import lines_only, pad_shape, polygon_parts
from pcbsense.model import Board, CheckResult
from pcbsense.nets import display_name, is_ground, is_power
from pcbsense.network import layer_depths
from pcbsense.parser.fabrication import place_on

ON_PATH_MM = 0.02
UNNAMED_MM2 = 5.0


def _numbers(coords) -> list[float]:
    return [round(value, 3) for x, y in coords for value in (x, y)]


def _area(shape: BaseGeometry) -> list[list[float]]:
    """Every ring of a shape as x, y, x, y ... The page fills them with the even-odd rule."""
    return [
        _numbers(ring.coords[:-1])
        for part in polygon_parts(shape) for ring in (part.exterior, *part.interiors)
    ]


def _ring(shape: BaseGeometry) -> list[float]:
    return _numbers(shape.simplify(0.02).exterior.coords[:-1])


def board_scene(board: Board, config: Config) -> dict:
    copper = Copper(board)
    nets = list(dict.fromkeys(
        [t.net for t in board.tracks] + [p.net for p in board.pads] + [v.net for v in board.vias]
        + [s.net for s in board.copper_shapes if s.net in board.unnamed]
    ))
    number = {net: i for i, net in enumerate(nets)}

    def fills(layer: str, test) -> list[list[float]]:
        return _area(copper.fills(layer, lambda net: test(net, config.nets)).simplify(0.01))

    depth = layer_depths(board)
    layers = [
        {
            "name": layer,
            "depth": round(depth[layer], 4),
            "ground": fills(layer, is_ground),
            "power": fills(layer, is_power),
            # Gerber only: copper areas nobody has named yet, so that the user can tap them.
            "unnamed": [
                [number[net], place_on(shape, layer), _area(shape.simplify(0.01))]
                for net, shape in _unnamed_areas(board, copper, layer)
            ],
            "tracks": [
                [number[t.net], round(t.width, 3), *_numbers(track_line(t).coords)]
                for t in board.tracks if t.layer == layer
            ],
            "pads": [
                [number[p.net], *_ring(pad_shape(p.at, p.size, p.shape, p.angle))]
                for p in board.pads if layer in p.layers and min(p.size) > 0
            ],
            "vias": [
                [number[v.net], *_numbers([v.at]), round(v.size, 3), round(v.drill, 3)]
                for v in board.vias if layer in v.layers
            ],
        }
        for layer in board.copper_layers
    ]
    outline = copper.outline
    return {
        "bounds": None if outline.is_empty else [round(v, 3) for v in outline.bounds],
        "outline": _area(outline.simplify(0.01)),
        "layers": layers,
        "gerber": board.from_gerber,
        "holes": _holes(board, number),
        "parts": [
            {"ref": part.ref, "back": part.layer == "B.Cu", "ring": _numbers(part.body)}
            for part in board.footprints
            # One pad or none: a mounting hole, a test point or a logo, not a part with a body.
            if part.fitted and part.body and len(part.pads) > 1
        ],
        "nets": [
            {
                "name": net,
                "label": display_name(net) or "no net",
                "kind": "ground" if is_ground(net, config.nets)
                else "power" if is_power(net, config.nets) else "signal",
            }
            for net in nets
        ],
    }


def _unnamed_areas(board: Board, copper: Copper, layer: str) -> list[tuple[str, BaseGeometry]]:
    """Large areas without a name. Small ones are pads, and a click on a track finds those."""
    nets = dict.fromkeys(s.net for s in board.copper_shapes
                         if s.layer == layer and s.net in board.unnamed)
    areas = [(net, copper.fills(layer, lambda other, net=net: other == net)) for net in nets]
    return [(net, area) for net, area in areas if area.area >= UNNAMED_MM2]


def _holes(board: Board, number: dict[str, int]) -> list[list[float]]:
    """Plated holes for the 3D view: net, x, y, drill, first and last copper layer."""
    order = {layer: i for i, layer in enumerate(board.copper_layers)}
    holes = [(v.net, v.at, v.drill, v.layers) for v in board.vias]
    # A slot has two sizes and the model keeps the longer one, so do not let it outgrow the pad.
    holes += [(p.net, p.at, min(p.drill, *p.size), p.layers) for p in board.pads if p.drill > 0]
    return [
        [number[net], *_numbers([at]), round(drill, 3), order[layers[0]], order[layers[-1]]]
        for net, at, drill, layers in holes if len(layers) > 1 and drill > 0
    ]


def signal_routes(board: Board, results: list[CheckResult]) -> list[dict]:
    """For each fast net: the way of the signal, and the way its return current takes."""
    fast = {net.name for result in results for net in result.checked_nets}
    findings = [finding for result in results for finding in result.findings]
    lines: dict[tuple[str, str], list[LineString]] = defaultdict(list)
    for track in board.tracks:
        if track.net in fast and track.start != track.end:
            lines[track.net, track.layer].append(track_line(track))
    routes = []
    for (net, layer), parts in lines.items():
        gaps = [
            (number, gap, back)
            for number, finding in enumerate(findings, 1)
            if finding.return_paths and finding.layer == layer
            and net in (finding.net, *finding.related_nets)
            for gap, back in zip(finding.gap_paths, finding.return_paths, strict=True)
        ]
        for path in lines_only(shapely.line_merge(shapely.union_all(parts))):
            if path.length < 1 or path.is_ring:
                continue
            back, crossed = _return_route(path, gaps)
            routes.append({
                "net": net,
                "layer": layer,
                "signal": _numbers(path.coords),
                "return": _numbers(back.coords),
                "length": round(path.length, 1),
                "findings": sorted(crossed),
            })
    return sorted(routes, key=lambda r: (not r["findings"], -r["length"]))


def _return_route(
    path: LineString, gaps: list[tuple[int, list, list]]
) -> tuple[LineString, set[int]]:
    """Follow the track, but take the way around at every gap that lies on it."""
    swaps = []
    for number, gap, back in gaps:
        ends = [Point(gap[0]), Point(gap[-1])]
        if all(path.distance(end) < ON_PATH_MM for end in ends):
            a, b = (path.project(end) for end in ends)
            swaps.append((min(a, b), max(a, b), back if a <= b else back[::-1], number))
    points: list[tuple[float, float]] = []
    at = 0.0
    for start, end, back, _ in sorted(swaps, key=lambda swap: swap[0]):
        if start < at:
            continue
        points += [*substring(path, at, start).coords, *back]
        at = end
    points += substring(path, at, path.length).coords
    return LineString(points), {number for *_, number in swaps}
