"""SVG drawings of the board. KiCad and SVG both point Y down, so no flipping is needed."""

from __future__ import annotations

from html import escape

import shapely
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from pcbsense.config import Config
from pcbsense.copper import Copper, track_line
from pcbsense.geometry import lines_only, pad_shape, polygon_parts
from pcbsense.model import Board, Finding
from pcbsense.nets import is_ground, is_power

ZOOM_MARGIN_MM = 6.0
ZOOM_MAX_MM = 40.0


def _n(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _ring(coords) -> str:
    points = [f"{_n(x)} {_n(y)}" for x, y in coords]
    return "M" + "L".join(points[:-1]) + "Z"


def _area_path(shape: BaseGeometry, css: str) -> str:
    data = "".join(
        _ring(ring.coords)
        for part in polygon_parts(shape) for ring in (part.exterior, *part.interiors)
    )
    return f'<path class="{css}" fill-rule="evenodd" d="{data}"/>' if data else ""


def _line_path(lines, css: str, width: float) -> str:
    data = "".join(
        "M" + "L".join(f"{_n(x)} {_n(y)}" for x, y in line.coords) for line in lines
    )
    return f'<path class="{css}" stroke-width="{_n(width)}" d="{data}"/>' if data else ""


class BoardDrawing:
    def __init__(self, board: Board, config: Config, fast_nets: set[str]) -> None:
        self.board = board
        self.copper = Copper(board)
        self.config = config
        self.fast = fast_nets
        self._planes: dict[tuple[str, str], BaseGeometry] = {}
        self._lines = [(track, track_line(track)) for track in board.tracks]

    def _plane(self, layer: str, kind: str) -> BaseGeometry:
        if (layer, kind) not in self._planes:
            test = is_ground if kind == "ground" else is_power
            self._planes[layer, kind] = self.copper.fills(
                layer, lambda net: test(net, self.config.nets)
            )
        return self._planes[layer, kind]

    def overview(self, findings: list[Finding]) -> str:
        """The whole board: outline, tracks, fast tracks and numbered findings."""
        outline = self.copper.outline
        if outline.is_empty:
            return ""
        x1, y1, x2, y2 = outline.bounds
        size = max(x2 - x1, y2 - y1)
        margin = size * 0.04
        thin = max(size / 900, 0.08)
        slow = [ln.simplify(0.05) for t, ln in self._lines if t.net not in self.fast]
        fast = [ln.simplify(0.02) for t, ln in self._lines if t.net in self.fast]
        parts = [
            _area_path(outline.simplify(0.02), "board"),
            *(
                _area_path(pad_shape(p.at, p.size, p.shape, p.angle).simplify(0.03), "pads")
                for p in self.board.pads if p.layers
            ),
            _line_path(slow, "slow", thin),
            _line_path(fast, "fast", thin * 2),
        ]
        radius = size * 0.017
        for number, finding in enumerate(findings, 1):
            for path in finding.gap_paths:
                css = "note" if finding.severity == "info" else "gap"
                parts.append(_line_path([shapely.LineString(path)], css, thin * 3.5))
            if finding.x is None or finding.y is None:
                continue
            parts.append(
                f'<a href="#finding-{number}"><title>{escape(finding.title)}</title>'
                f'<circle class="mark {finding.severity}" cx="{_n(finding.x)}" '
                f'cy="{_n(finding.y)}" r="{_n(radius)}" stroke-width="{_n(thin * 1.5)}"/>'
                f'<text class="mark-text" x="{_n(finding.x)}" y="{_n(finding.y)}" '
                f'dy=".35em" font-size="{_n(radius * 1.25)}">{number}</text></a>'
            )
        view = (x1 - margin, y1 - margin, x2 - x1 + 2 * margin, y2 - y1 + 2 * margin)
        return self._svg(view, parts, "The whole board with numbered findings", "overview")

    def zoom(self, finding: Finding) -> str:
        """A close-up: the plane layer under the fast track, and the uncovered part."""
        if finding.x is None or finding.y is None or not finding.gap_paths:
            return ""
        # The first path of a gap finding is the worst one; keep it centred.
        x1, y1, x2, y2 = shapely.LineString(finding.gap_paths[0]).bounds
        half = min(max(x2 - x1, y2 - y1) / 2 + ZOOM_MARGIN_MM, ZOOM_MAX_MM / 2)
        cx, cy = finding.x, finding.y
        if not finding.reference_layers and max(x2 - x1, y2 - y1) < 2 * half * 1.4:
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2  # a whole track, not one spot on it
        width, height = 2 * half * 1.5, 2 * half
        window = box(cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)
        bounds = window.bounds
        nets = {finding.net, *finding.related_nets}
        # A finding about the track itself has no plane. Then show what else is on its layer.
        refs = finding.reference_layers or [finding.layer]

        def clip(shape: BaseGeometry) -> BaseGeometry:
            return shapely.clip_by_rect(shape, *bounds)

        parts = [_area_path(clip(self.copper.outline), "board")]
        for layer in refs:
            parts.append(_area_path(clip(self._plane(layer, "ground")).simplify(0.01), "ground"))
            parts.append(_area_path(clip(self._plane(layer, "power")).simplify(0.01), "power"))
        blockers = [
            line.buffer(track.width / 2, quad_segs=4) for track, line in self._lines
            if track.layer in refs and track.net not in nets
            and not is_ground(track.net, self.config.nets)
            and line.intersects(window)
        ]
        if blockers:
            parts.append(_area_path(clip(shapely.union_all(blockers)), "blocker"))
        for pad in self.board.pads:
            own = pad.net in nets and finding.layer in pad.layers
            if own or set(pad.layers) & set(refs):
                shape = pad_shape(pad.at, pad.size, pad.shape, pad.angle)
                if shape.intersects(window):
                    parts.append(_area_path(clip(shape), "pad"))
        for via in self.board.vias:
            if not set(via.layers) & set(refs):
                continue
            shape = shapely.Point(via.at).buffer(via.size / 2, quad_segs=6)
            if shape.intersects(window):
                parts.append(_area_path(clip(shape), "pad"))
        for track, line in self._lines:
            if track.net in nets and track.layer == finding.layer and line.intersects(window):
                pieces = lines_only(clip(line))
                parts.append(_line_path(pieces, "fast", max(track.width, 0.1)))
        css = "note" if finding.severity == "info" else "gap"
        pieces = [
            piece for path in finding.gap_paths
            for piece in lines_only(clip(shapely.LineString(path)))
        ]
        parts.append(_line_path(pieces, css, max(half / 40, 0.2)))
        parts.append(self._scale_bar(bounds, half))
        view = (bounds[0], bounds[1], width, height)
        return self._svg(view, parts, f"Close-up of: {finding.title}", "zoom")

    @staticmethod
    def _scale_bar(bounds: tuple[float, float, float, float], half: float) -> str:
        length = 5 if half > 8 else 2
        x, y = bounds[0] + half * 0.12, bounds[3] - half * 0.12
        size = half * 0.13
        return (
            f'<path class="scale" stroke-width="{_n(half / 60)}" '
            f'd="M{_n(x)} {_n(y)}h{length}"/>'
            f'<text class="scale-text" x="{_n(x)}" y="{_n(y - size * 0.4)}" '
            f'font-size="{_n(size)}">{length} mm</text>'
        )

    @staticmethod
    def _svg(view: tuple[float, ...], parts: list[str], label: str, css: str) -> str:
        box_text = " ".join(_n(v) for v in view)
        return (
            f'<svg class="{css}" xmlns="http://www.w3.org/2000/svg" viewBox="{box_text}" '
            f'role="img" aria-label="{escape(label, quote=True)}">{"".join(parts)}</svg>'
        )
