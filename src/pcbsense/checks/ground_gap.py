"""Finds fast signals that cross a gap in the plane under them.

The idea, for each fast net on each layer:

1. Find its reference: the nearest layer above and below that is mostly ground or power.
2. Take the centre line of the track and subtract the ground copper of the reference.
   What is left is track with no ground under it.
3. Measure how far the return current must detour to get around the hole.
4. Drop small holes (via and pad clearances) and group what remains.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import split, substring

from pcbsense.checks import ground_gap_text as text
from pcbsense.config import Config, GroundGapConfig
from pcbsense.copper import Copper, track_line
from pcbsense.geometry import lines_only, pad_shape, polygon_parts, polygons_only
from pcbsense.model import (
    Board,
    CheckResult,
    CheckStatus,
    Confidence,
    Finding,
    Severity,
)
from pcbsense.nets import FastNet, find_fast_nets, is_ground, is_power, rise_time_ns
from pcbsense.physics.signals import critical_length_mm

CHECK_NAME = "Ground gaps under fast signals"


@dataclass
class Gap:
    """One piece of one fast track with nothing solid under it."""

    net: FastNet
    layer: str
    references: tuple[str, ...]
    line: LineString
    void: BaseGeometry  # the hole in the plane, near the track
    detour: float  # extra distance for the return current, mm
    detour_is_minimum: bool  # the hole continues past the search radius
    coplanar: bool  # ground copper runs beside the track on its own layer

    @property
    def size(self) -> float:
        return max(self.detour, self.line.length)


class _Planes:
    """Ground and power copper of each layer, computed once."""

    def __init__(self, board: Board, config: Config) -> None:
        self.copper = Copper(board)
        self._layers = board.copper_layers
        self._config = config
        self._ground: dict[str, BaseGeometry] = {}
        self._power: dict[str, BaseGeometry] = {}
        self._is_plane: dict[str, bool] = {}
        self._unnamed_nets = board.unnamed
        self._unnamed: dict[str, BaseGeometry] = {}

    def _ground_net(self, net: str) -> bool:
        return is_ground(net, self._config.nets)

    def _power_net(self, net: str) -> bool:
        return is_power(net, self._config.nets)

    def ground(self, layer: str) -> BaseGeometry:
        if layer not in self._ground:
            fills = self.copper.fills(layer, self._ground_net)
            routed = self.copper.routed(layer, self._ground_net)
            self._ground[layer] = polygons_only(fills.union(routed))
        return self._ground[layer]

    def power(self, layer: str) -> BaseGeometry:
        if layer not in self._power:
            self._power[layer] = self.copper.fills(layer, self._power_net)
        return self._power[layer]

    def unnamed(self, layer: str) -> BaseGeometry:
        """Copper areas of Gerber files that nobody has given a name. They may be ground."""
        if layer not in self._unnamed:
            self._unnamed[layer] = (
                self.copper.fills(layer, self._unnamed_nets.__contains__)
                if self._unnamed_nets else Polygon()
            )
        return self._unnamed[layer]

    def over_unnamed(self, layer: str, path: BaseGeometry) -> str | None:
        """A layer on which most of this path runs over copper without a name."""
        for other in self._layers if self._unnamed_nets else ():
            if other != layer and (
                path.intersection(self.unnamed(other)).length >= 0.5 * path.length
            ):
                return other
        return None

    def is_plane(self, layer: str) -> bool:
        if layer not in self._is_plane:
            board_area = self.copper.outline.area
            filled = self.ground(layer).area + self.power(layer).area
            share = filled / board_area if board_area else 0.0
            self._is_plane[layer] = share >= self._config.ground_gap.plane_min_coverage
        return self._is_plane[layer]

    def references(self, layer: str, path: BaseGeometry) -> tuple[str, ...]:
        """Nearest layer on each side that can carry the return current.

        Layers in between with only a few tracks are skipped, because the field passes
        them. A smaller ground patch also counts when it sits under most of this track.
        """
        index = self._layers.index(layer)
        found = []
        for side in (reversed(self._layers[:index]), self._layers[index + 1 :]):
            for candidate in side:
                if self.is_plane(candidate) or (
                    path.intersection(self.ground(candidate)).length >= 0.5 * path.length
                ):
                    found.append(candidate)
                    break
        return tuple(found)


def check_ground_gaps(board: Board, config: Config) -> CheckResult:
    fast = find_fast_nets(board.nets, config.nets)
    routed = {t.net for t in board.tracks}
    fast = {name: net for name, net in fast.items() if name in routed}
    if not fast:
        if board.unnamed:
            return _not_checked(
                "These Gerber files do not say what every net is called, and no fast net was "
                "recognised.",
                text.name_it(board, "fast", config),
            )
        return _not_checked(
            "No fast nets were recognised, so there was nothing to check.",
            "List your fast nets in a settings file, for example: "
            '[nets] fast = ["USB_*", "*CLK*"]',
        )

    ground_zones = [
        z for z in board.zones if is_ground(z.net, config.nets) and not z.is_teardrop
    ]
    ground_nets = [net for net in board.nets if is_ground(net, config.nets)]
    if not ground_nets and board.unnamed:
        return _not_checked(
            "These Gerber files do not say which copper is ground.",
            text.name_it(board, "ground", config),
        )
    if not ground_nets:
        return _not_checked(
            "No ground net was recognised.",
            'Name it in the settings file, for example: [nets] ground = ["MY_GND"]',
        )
    if ground_zones and not any(z.fills for z in ground_zones):
        return _not_checked(
            "The ground zones are not filled, so the file does not contain the real copper.",
            "In KiCad, press B to refill all zones, save the board and run PCBSense again.",
        )

    planes = _Planes(board, config)
    settings = config.ground_gap
    result = CheckResult(CHECK_NAME, CheckStatus.CHECKED, "")
    gaps: list[Gap] = []
    no_reference: dict[str, list[tuple[FastNet, BaseGeometry]]] = defaultdict(list)
    over_power: dict[tuple[str, str], list[tuple[FastNet, LineString]]] = defaultdict(list)
    checked_length = 0.0
    doubtful: list[str] = []  # layers with copper that has no name, one entry for each place

    for (net, layer), path in _fast_paths(board, fast).items():
        checked_length += path.length
        references = planes.references(layer, path)
        if not references:
            unnamed = planes.over_unnamed(layer, path)
            if unnamed:
                doubtful.append(unnamed)
                continue
            no_reference[layer].append((fast[net], path))
            continue
        path = _without_pad_escapes(path, board, net, layer, settings.pad_escape_mm)
        uncovered = path
        for reference in references:
            uncovered = uncovered.difference(planes.ground(reference))
        for reference in references:
            power = planes.power(reference)
            for piece in lines_only(uncovered.intersection(power)):
                over_power[layer, reference].append((fast[net], piece))
            uncovered = uncovered.difference(power)
        for line in lines_only(_merge(uncovered)):
            gap = _measure(line, fast[net], layer, references, planes, settings)
            if gap is None:
                continue
            unnamed = planes.over_unnamed(layer, line)
            if unnamed:
                doubtful.append(unnamed)
            else:
                gaps.append(gap)

    if doubtful:
        result.status = CheckStatus.PARTIAL
        result.notes.append(
            f"{len(doubtful)} place(s) were not judged. The copper under them, on "
            f"{', '.join(dict.fromkeys(doubtful))}, has no name, so it may or may not be ground. "
            + text.name_it(board, "ground", config)
        )
    gaps, unfilled = _drop_unfilled_areas(gaps, ground_zones)
    if unfilled:
        result.status = CheckStatus.PARTIAL
        result.notes.append(
            f"{unfilled} place(s) were not checked because a ground zone there has no fill. "
            "Refill zones in KiCad (press B), save and run again."
        )
    if not planes.copper.outline_is_exact:
        result.notes.append(
            "The board outline is not closed, so its size was estimated from the copper."
        )
    # Gerber files hold the finished copper. There is no fill that could be out of date.
    stale = None if board.from_gerber else _stale_fill_layer(board, planes, config)
    if stale:
        result.status = CheckStatus.PARTIAL
        result.notes.append(
            f"A track overlaps the ground fill on {stale}. The zone fill looks out of date. "
            "Refill zones in KiCad (press B), save and run again."
        )

    if no_reference:
        result.findings.extend(_no_plane_findings(no_reference, board, planes, config))
    for group in _group(gaps, settings.group_distance_mm):
        result.findings.append(_gap_finding(group, board, planes, config))
    for (layer, reference), pieces in over_power.items():
        finding = _power_finding(layer, reference, pieces, board, settings)
        if finding:
            result.findings.append(finding)

    result.checked_nets = sorted(fast.values(), key=lambda n: n.name)
    result.summary = (
        f"Checked {checked_length:.0f} mm of track on {len(fast)} fast net(s)."
    )
    return result


def _not_checked(reason: str, needed: str) -> CheckResult:
    return CheckResult(CHECK_NAME, CheckStatus.NOT_CHECKED, reason, notes=[needed])


def _merge(shape: BaseGeometry) -> BaseGeometry:
    """Join touching lines, so a gap that spans two track segments counts once."""
    lines = lines_only(shape)
    return shapely.line_merge(shapely.union_all(lines)) if lines else LineString()


def _fast_paths(board: Board, fast: dict[str, FastNet]) -> dict[tuple[str, str], BaseGeometry]:
    lines: dict[tuple[str, str], list[LineString]] = defaultdict(list)
    for track in board.tracks:
        if track.net in fast and track.layer in board.copper_layers:
            line = track_line(track)
            if line.length > 0:
                lines[track.net, track.layer].append(line)
    return {key: _merge(shapely.union_all(parts)) for key, parts in lines.items()}


def _without_pad_escapes(
    path: BaseGeometry, board: Board, net: str, layer: str, escape: float
) -> BaseGeometry:
    """Remove the short run next to the net's own pads and vias."""
    areas = [
        pad_shape(p.at, p.size, p.shape, p.angle).buffer(escape)
        for p in board.pads if p.net == net and layer in p.layers
    ]
    areas += [
        Point(v.at).buffer(v.size / 2 + escape)
        for v in board.vias if v.net == net and layer in v.layers
    ]
    return path.difference(shapely.union_all(areas)) if areas else path


def _measure(
    line: LineString,
    net: FastNet,
    layer: str,
    references: tuple[str, ...],
    planes: _Planes,
    settings: GroundGapConfig,
) -> Gap | None:
    """Measure one uncovered piece. Returns None when it is too small to matter."""
    if line.length < settings.min_gap_mm:
        return None
    radius = settings.search_radius_mm
    window = line.buffer(radius)
    void = window.intersection(planes.copper.outline)
    for reference in references:
        for plane in (planes.ground(reference), planes.power(reference)):
            nearby = shapely.make_valid(shapely.clip_by_rect(plane, *window.bounds))
            void = void.difference(nearby)
    void = shapely.union_all([p for p in polygon_parts(void) if p.distance(line) < 1e-3])
    detour = detour_around(line, void)
    if detour < settings.min_detour_mm and line.length < settings.long_run_mm:
        return None
    return Gap(
        net=net,
        layer=layer,
        references=references,
        line=line,
        void=void,
        detour=min(detour, 2 * radius),
        detour_is_minimum=detour >= 2 * radius * 0.98,
        coplanar=_has_coplanar_ground(line, planes.ground(layer), settings),
    )


def detour_around(line: LineString, void: BaseGeometry) -> float:
    """Extra distance the return current travels to get around a hole.

    The current wants to stay under the track. At a slot it must go sideways to the nearer
    end, cross there, and come back: twice the distance to that end.

        plane  |  slot  |  plane
          -----+        +-----        <- track
               |        |  ^
               |        |  | s        detour = 2 * s, using the smaller s of both sides
               +--------+  v

    The hole is cut along the track, and s is the farthest point of the hole on each side.
    """
    sides = _sides(line, void)
    return 2 * min(reach for reach, _ in sides) if sides else 0.0


def return_path(line: LineString, void: BaseGeometry) -> LineString:
    """A drawing of the way around the hole on its shorter side, for the reports.

    It is the shape a tight string takes, from one end of the uncovered track to the other.
    The number in the report comes from `detour_around`, not from this line.
    """
    sides = _sides(line, void)
    if not sides:
        return line
    piece = min(sides, key=lambda side: side[0])[1]
    ring = piece.union(line).convex_hull.exterior
    if ring is None or ring.is_empty:
        return line
    a, b = (ring.project(Point(line.coords[i])) for i in (0, -1))
    low, high = min(a, b), max(a, b)
    one = list(substring(ring, low, high).coords)
    other = (
        list(substring(ring, high, ring.length).coords) + list(substring(ring, 0, low).coords)[1:]
    )
    if a > b:
        one.reverse()
    else:
        other.reverse()
    ways = [LineString([line.coords[0], *way, line.coords[-1]]) for way in (one, other)]
    return max(ways, key=lambda way: way.hausdorff_distance(line)).simplify(0.01)


def _sides(line: LineString, void: BaseGeometry) -> list[tuple[float, Polygon]]:
    """The part of the hole on each side of the track, and how far it reaches.

    Empty when the hole does not lie on both sides.
    """
    reach = max(void.length, 1.0)
    points = list(line.coords)
    first = _extend(points[1], points[0], reach)
    last = _extend(points[-2], points[-1], reach)
    cutter = LineString([first, *points, last])
    middle = line.interpolate(0.5, normalized=True)
    ahead = line.interpolate(min(0.5 * line.length + 0.01, line.length))
    length = math.hypot(ahead.x - middle.x, ahead.y - middle.y)
    if length == 0:
        return []
    step = 0.01 / length
    nx, ny = -(ahead.y - middle.y) * step, (ahead.x - middle.x) * step
    pieces = [
        part for hole in polygon_parts(void) for part in polygon_parts(split(hole, cutter))
    ]
    sides = []
    for sign in (1, -1):
        probe = Point(middle.x + sign * nx, middle.y + sign * ny)
        side = next((p for p in pieces if p.covers(probe)), None)
        if side is None:
            return []
        corners = shapely.points(shapely.get_coordinates(side.exterior))
        sides.append((float(shapely.distance(corners, line).max()), side))
    return sides


def _extend(
    before: tuple[float, float], end: tuple[float, float], by: float
) -> tuple[float, float]:
    dx, dy = end[0] - before[0], end[1] - before[1]
    length = math.hypot(dx, dy) or 1.0
    return end[0] + dx / length * by, end[1] + dy / length * by


def _has_coplanar_ground(
    line: BaseGeometry, ground: BaseGeometry, settings: GroundGapConfig
) -> bool:
    """True if ground copper runs along at least 80 % of the line, close to the track.

    The track width is not known here, so 0.5 mm is added for half a wide track.
    """
    if ground.is_empty:
        return False
    near = shapely.clip_by_rect(ground, *line.buffer(3).bounds)
    beside = line.intersection(near.buffer(settings.coplanar_distance_mm + 0.5))
    return beside.length >= 0.8 * line.length


def _drop_unfilled_areas(gaps: list[Gap], ground_zones: list) -> tuple[list[Gap], int]:
    """A gap inside an unfilled ground zone may not be real, so do not report it."""
    empty: dict[str, list[Polygon]] = defaultdict(list)
    for zone in ground_zones:
        if len(zone.outline) >= 3 and zone.fill_enabled:
            for layer in set(zone.layers) - {fill.layer for fill in zone.fills}:
                empty[layer].append(Polygon(zone.outline).buffer(0))
    if not empty:
        return gaps, 0
    kept = []
    for gap in gaps:
        middle = gap.line.interpolate(0.5, normalized=True)
        if not any(area.covers(middle) for ref in gap.references for area in empty[ref]):
            kept.append(gap)
    return kept, len(gaps) - len(kept)


def _stale_fill_layer(board: Board, planes: _Planes, config: Config) -> str | None:
    """Ground copper on top of another net's track means the fill is older than the track."""
    for layer in board.copper_layers:
        fill = planes.copper.fills(layer, lambda n: is_ground(n, config.nets))
        lines = [
            track_line(t) for t in board.tracks
            if t.layer == layer and t.net and not is_ground(t.net, config.nets)
        ]
        if lines and not fill.is_empty:
            shapely.prepare(fill)
            inside = shapely.intersects(fill, lines)
            overlap = sum(
                line.intersection(fill).length
                for line, hit in zip(lines, inside, strict=True) if hit
            )
            if overlap > 0.5:  # mm; less than this can be a net tie or rounding
                return layer
    return None


def _group(gaps: list[Gap], distance: float) -> list[list[Gap]]:
    """Gaps close together on one layer are one layout problem. Largest gap comes first."""
    groups = []
    for layer in dict.fromkeys(gap.layer for gap in gaps):
        members = [gap for gap in gaps if gap.layer == layer]
        blobs = polygon_parts(
            shapely.union_all([g.line.buffer(distance / 2) for g in members])
        )
        for blob in blobs:
            inside = [g for g in members if blob.intersects(g.line)]
            groups.append(sorted(inside, key=lambda g: -g.size))
    return groups


def _coords(line: LineString) -> list[tuple[float, float]]:
    return [(round(x, 4), round(y, 4)) for x, y in line.coords]


def _best(levels: list[Confidence]) -> Confidence:
    order = [Confidence.LOW, Confidence.MEDIUM, Confidence.HIGH]
    return max(levels, key=order.index)


def _gap_finding(group: list[Gap], board: Board, planes: _Planes, config: Config) -> Finding:
    settings = config.ground_gap
    worst = group[0]
    nets = list(dict.fromkeys(gap.net.name for gap in group))
    coplanar = all(gap.coplanar for gap in group)
    confidence = _best([gap.net.confidence for gap in group])
    severity = Severity.HIGH if worst.size >= settings.high_severity_mm else Severity.MEDIUM
    if coplanar:
        confidence = confidence.lowered()
        severity = Severity.LOW

    rise = min((t for n in nets if (t := rise_time_ns(n, config.nets))), default=None)
    short_limits = None
    if rise is not None:
        # Er_eff between 3 (outer track) and 4.5 (inner track) covers normal FR-4 boards.
        short_limits = critical_length_mm(rise, 4.5), critical_length_mm(rise, 3.0)
        if not worst.detour_is_minimum and worst.size < short_limits[0]:
            severity = Severity.LOW

    centre = worst.line.interpolate(0.5, normalized=True)
    cause = _find_cause(worst, board, planes, config)
    covered_by = _reference_words(worst.references)
    return Finding(
        rule_id="GND-GAP",
        title=text.gap_title(nets, cause),
        severity=severity,
        confidence=confidence,
        net=worst.net.name,
        related_nets=nets[1:],
        layer=worst.layer,
        x=round(centre.x, 3),
        y=round(centre.y, 3),
        measured=text.gap_measured(worst.line.length, worst.detour, worst.detour_is_minimum),
        limit=text.gap_limit(settings),
        what=text.gap_what(nets, worst.layer, covered_by, worst.line.length, cause),
        why=text.gap_why(worst.detour, worst.detour_is_minimum, coplanar, rise, short_limits),
        fix=text.gap_fix(cause, covered_by, len(board.copper_layers)),
        bench_test=text.gap_test(worst.net.name, rise),
        gap_paths=[_coords(gap.line) for gap in group],
        return_paths=[_coords(return_path(gap.line, gap.void)) for gap in group],
        reference_layers=list(worst.references),
    )


def _reference_words(references: tuple[str, ...]) -> str:
    return " and ".join(references)


def _find_cause(gap: Gap, board: Board, planes: _Planes, config: Config) -> text.Cause:
    """Explain the hole by what sits inside it.

    A track or pad is blamed only if most of the uncovered length is right next to it.
    Otherwise the area simply has no ground, and naming a culprit would mislead.
    """
    near_mm = 1.5  # a normal clearance (0.2 to 0.5 mm) plus half of a wide track or pad
    refs = set(gap.references)
    own = {gap.net.name}

    def explains(shapes: list[BaseGeometry]) -> bool:
        if not shapes:
            return False
        beside = gap.line.intersection(shapely.union_all([s.buffer(near_mm) for s in shapes]))
        return beside.length >= 0.7 * gap.line.length

    tracks: dict[str, list[BaseGeometry]] = defaultdict(list)
    for track in board.tracks:
        if track.layer in refs and track.net not in own and not is_ground(track.net, config.nets):
            line = track_line(track)
            if line.distance(gap.line) < near_mm:
                tracks[track.net or "a track with no net"].append(line)
    if explains([line for lines in tracks.values() for line in lines]):
        return text.Cause("track", tuple(tracks))

    barrels: list[BaseGeometry] = [
        Point(v.at).buffer(v.size / 2)
        for v in board.vias if refs & set(v.layers) and not is_ground(v.net, config.nets)
    ] + [
        pad_shape(p.at, p.size, p.shape, p.angle)
        for p in board.pads if refs & set(p.layers) and not is_ground(p.net, config.nets)
    ]
    barrels = [b for b in barrels if b.distance(gap.line) < near_mm]
    if len(barrels) >= 2 and explains(barrels):
        return text.Cause("barrels", count=len(barrels))
    if any(planes.power(ref).distance(gap.line) < 1e-3 for ref in gap.references):
        return text.Cause("split")
    return text.Cause("empty")


def _no_plane_findings(
    missing: dict[str, list[tuple[FastNet, BaseGeometry]]],
    board: Board,
    planes: _Planes,
    config: Config,
) -> list[Finding]:
    """One finding for the board, or one per layer if only some layers lack a plane."""
    any_plane = any(planes.is_plane(layer) for layer in board.copper_layers)
    groups = [(layer,) for layer in missing] if any_plane else [tuple(missing)]
    findings = []
    for layers in groups:
        members = [(net, layer, path) for layer in layers for net, path in missing[layer]]
        total = sum(path.length for _, _, path in members)
        if any_plane and total < config.ground_gap.long_run_mm:
            continue  # only a short hop on this layer
        beside = sum(
            path.length for _, layer, path in members
            if _has_coplanar_ground(path, planes.ground(layer), config.ground_gap)
        )
        coplanar = beside >= 0.8 * total
        confidence = _best([net.confidence for net, _, _ in members])
        severity = Severity.HIGH if not any_plane else Severity.MEDIUM
        if coplanar:
            confidence, severity = confidence.lowered(), Severity.LOW
        names = list(dict.fromkeys(net.name for net, _, _ in members))
        findings.append(Finding(
            rule_id="GND-NONE",
            title=text.no_plane_title(layers, any_plane),
            severity=severity,
            confidence=confidence,
            net=names[0],
            related_nets=names[1:],
            layer=", ".join(layers),
            x=None,
            y=None,
            measured=text.no_plane_measured(board, planes, layers, any_plane),
            limit=(
                "ground copper on "
                f"{config.ground_gap.plane_min_coverage:.0%} of another layer, "
                "or under half of the track"
            ),
            what=text.no_plane_what(names, layers, any_plane),
            why=text.NO_PLANE_WHY + (text.COPLANAR_NOTE if coplanar else ""),
            fix=text.no_plane_fix(board),
            bench_test=text.NO_PLANE_TEST,
        ))
    return findings


def _power_finding(
    layer: str,
    reference: str,
    pieces: list[tuple[FastNet, LineString]],
    board: Board,
    settings: GroundGapConfig,
) -> Finding | None:
    totals: dict[str, float] = defaultdict(float)
    for net, line in pieces:
        totals[net.name] += line.length
    names = [n for n, t in sorted(totals.items(), key=lambda i: -i[1])
             if t >= settings.long_run_mm]
    if not names:
        return None
    kept = [(net, line) for net, line in pieces if net.name in names]
    longest = max((line for _, line in kept), key=lambda line: line.length)
    centre = longest.interpolate(0.5, normalized=True)
    return Finding(
        rule_id="GND-POWER-REF",
        title=f"Fast tracks on {layer} use a power plane as their reference",
        severity=Severity.INFO,
        confidence=_best([net.confidence for net, _ in kept]),
        net=names[0],
        related_nets=names[1:],
        layer=layer,
        x=round(centre.x, 3),
        y=round(centre.y, 3),
        measured=f"{sum(totals[n] for n in names):.1f} mm over power copper on {reference}",
        limit="none, this is a note",
        what=text.power_what(names, layer, reference),
        why=text.POWER_WHY,
        fix=text.POWER_FIX,
        bench_test=text.POWER_TEST,
        gap_paths=[_coords(line) for _, line in kept],
        reference_layers=[reference],
    )
