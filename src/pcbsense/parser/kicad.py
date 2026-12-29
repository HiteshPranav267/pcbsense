"""Turns a .kicad_pcb file into a Board.

Supports KiCad 6 and newer. The largest format change is how nets are written:

    KiCad 6 to 9:  (net 1 "VCC") listed once, then (net 1) on each track
    KiCad 10:      no list, and (net "VCC") on each track

`_Nets.name` hides that difference from the rest of the program.
"""

from __future__ import annotations

from pathlib import Path

from pcbsense.geometry import arc_points, circle_points, rotate
from pcbsense.model import (
    Board,
    CopperPolygon,
    Footprint,
    Pad,
    Point,
    StackupLayer,
    Track,
    Via,
    Zone,
)
from pcbsense.parser.sexpr import (
    Node,
    Quoted,
    SExprError,
    child,
    children,
    number,
    parse,
    value,
)

OLDEST_SUPPORTED = 20211014  # KiCad 6.0
NEWEST_TESTED = 20260206  # KiCad 10.0
FAB_LAYERS = ("F.Fab", "B.Fab")  # drawings of the parts themselves


class BoardError(Exception):
    """The file cannot be used. The message is meant for the user."""


class _Nets:
    def __init__(self, root: Node) -> None:
        self._by_number: dict[str, str] = {}
        self.names: dict[str, None] = {}  # a dict keeps the file order and removes repeats
        for net in children(root, "net"):
            if len(net) >= 3:
                self._by_number[str(net[1])] = str(net[2])
                self._remember(str(net[2]))

    def _remember(self, name: str) -> str:
        if name:
            self.names.setdefault(name)
        return name

    def name(self, node: Node) -> str:
        """Net name of a track, via, pad, zone or shape. Empty when it has no net."""
        net = child(node, "net")
        if net is None or len(net) < 2:
            return ""
        if len(net) >= 3:  # pads before KiCad 10: (net 1 "VCC")
            return self._remember(str(net[2]))
        if isinstance(net[1], Quoted):  # KiCad 10: (net "VCC")
            return self._remember(str(net[1]))
        return self._by_number.get(net[1], "")


def load_board(path: str | Path) -> Board:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise BoardError(f"File not found: {path}") from None
    except (OSError, UnicodeDecodeError) as error:
        raise BoardError(f"Cannot read {path}: {error}") from None
    return parse_board(text, path)


def parse_board(text: str, path: Path) -> Board:
    """Build a board from the text of a file. `path` is only used for its name."""
    try:
        root = parse(text)
    except SExprError as error:
        raise BoardError(f"{path.name} is not a readable KiCad board: {error}") from None
    try:
        return _build(root, path)
    except (ValueError, IndexError, TypeError) as error:
        raise BoardError(f"{path.name} has data PCBSense does not understand: {error}") from error


def _build(root: Node, path: Path) -> Board:
    if not root or root[0] != "kicad_pcb":
        raise BoardError(f"{path.name} is not a KiCad board (.kicad_pcb) file")
    version = int(number(root, "version", 0) or 0)
    if version < OLDEST_SUPPORTED:
        raise BoardError(
            f"{path.name} was saved by a KiCad version older than 6. "
            "Open it in a current KiCad, refill zones (press B) and save."
        )
    copper = _copper_layers(root)
    nets = _Nets(root)
    general = child(root, "general")
    board = Board(
        path=path,
        format_version=version,
        generator=" ".join(
            v for v in (value(root, "generator"), value(root, "generator_version")) if v
        ),
        thickness=number(general, "thickness") if general else None,
        copper_layers=copper,
        nets=[],
        stackup=_stackup(root),
    )
    if version > NEWEST_TESTED:
        board.warnings.append(
            f"This file format ({version}) is newer than the newest one tested "
            f"({NEWEST_TESTED}). Results may be incomplete."
        )

    zones_in_footprints = 0
    for node in root:
        if type(node) is not list or not node:
            continue
        kind = node[0]
        if kind == "segment":
            board.tracks.append(_track(node, nets))
        elif kind == "arc":
            board.tracks.append(_track(node, nets, is_arc=True))
        elif kind == "via":
            board.vias.append(_via(node, nets, copper))
        elif kind == "zone":
            zone = _zone(node, nets, copper)
            if zone is not None:
                board.zones.append(zone)
        elif kind == "footprint":
            board.footprints.append(_footprint(node, nets, copper))
            board.edge_paths.extend(_footprint_edges(node))
            zones_in_footprints += sum(
                1 for z in children(node, "zone") if child(z, "keepout") is None
            )
        elif kind.startswith("gr_"):
            _graphic(node, nets, board)
    if zones_in_footprints:
        board.warnings.append(
            f"{zones_in_footprints} copper zone(s) inside footprints were ignored."
        )
    board.nets = list(nets.names)
    return board


def _xy(node: Node | None) -> Point:
    if node is None:
        raise ValueError("a position is missing")
    return float(node[1]), float(node[2])


def _copper_layers(root: Node) -> list[str]:
    """Copper layers from top to bottom. The numbers in the file changed in KiCad 9,
    so the order comes from the fixed names: F.Cu, In1.Cu, In2.Cu ... B.Cu."""
    layers = child(root, "layers")
    names = [str(item[1]) for item in layers or [] if type(item) is list and len(item) > 1]
    copper = [name for name in names if name.endswith(".Cu")]
    if not copper:
        raise BoardError("The board has no copper layers")

    def depth(name: str) -> int:
        if name == "F.Cu":
            return 0
        return 1000 if name == "B.Cu" else int(name.removeprefix("In").removesuffix(".Cu"))

    return sorted(copper, key=depth)


def _expand_layers(names: list[str], copper: list[str]) -> tuple[str, ...]:
    """Expand KiCad's short forms: "*.Cu" is every copper layer, "F&B.Cu" the outer two."""
    found: set[str] = set()
    for name in names:
        if name == "*.Cu":
            found.update(copper)
        elif name == "F&B.Cu":
            found.update(("F.Cu", "B.Cu"))
        else:
            found.add(name)
    return tuple(layer for layer in copper if layer in found)


def _layers_of(node: Node, copper: list[str]) -> tuple[str, ...]:
    names: list[str] = []
    for key in ("layer", "layers"):
        found = child(node, key)
        if found:
            names.extend(str(item) for item in found[1:] if type(item) is not list)
    return _expand_layers(names, copper)


def _stackup(root: Node) -> list[StackupLayer]:
    setup = child(root, "setup")
    stackup = child(setup, "stackup") if setup else None
    return [
        StackupLayer(
            name=str(layer[1]),
            kind=value(layer, "type", "") or "",
            thickness=number(layer, "thickness"),
            epsilon_r=number(layer, "epsilon_r"),
        )
        for layer in children(stackup or [], "layer")
    ]


def _track(node: Node, nets: _Nets, is_arc: bool = False) -> Track:
    return Track(
        net=nets.name(node),
        layer=value(node, "layer", "") or "",
        width=number(node, "width", 0.0) or 0.0,
        start=_xy(child(node, "start")),
        end=_xy(child(node, "end")),
        mid=_xy(child(node, "mid")) if is_arc else None,
    )


def _via(node: Node, nets: _Nets, copper: list[str]) -> Via:
    named = [layer for layer in _layers_of(node, copper)]
    if len(named) >= 2:  # the file gives the first and last layer; fill in those between
        first, last = copper.index(named[0]), copper.index(named[-1])
        named = copper[first : last + 1]
    return Via(
        net=nets.name(node),
        at=_xy(child(node, "at")),
        size=number(node, "size", 0.0) or 0.0,
        drill=number(node, "drill", 0.0) or 0.0,
        layers=tuple(named),
    )


def _points(node: Node) -> tuple[Point, ...]:
    """Read (pts (xy 1 2) (arc (start ..) (mid ..) (end ..)) ...)."""
    result: list[Point] = []
    for item in child(node, "pts") or []:
        if type(item) is not list:
            continue
        if item[0] == "xy":
            result.append(_xy(item))
        elif item[0] == "arc":
            result.extend(
                arc_points(*(_xy(child(item, key)) for key in ("start", "mid", "end")))
            )
    return tuple(result)


def _zone(node: Node, nets: _Nets, copper: list[str]) -> Zone | None:
    if child(node, "keepout") is not None:
        return None  # a rule area, not copper
    layers = _layers_of(node, copper)
    if not layers:
        return None  # a zone on a mask or silkscreen layer
    net = nets.name(node)
    fills = []
    for polygon in children(node, "filled_polygon"):
        points = _points(polygon)
        layer = value(polygon, "layer") or layers[0]
        if len(points) >= 3 and layer in copper:
            fills.append(CopperPolygon(net=net, layer=str(layer), points=points))
    fill = child(node, "fill")
    attributes = child(node, "attr")
    outline = child(node, "polygon")
    connect = child(node, "connect_pads")
    clearance = number(connect, "clearance") if connect else None
    thickness = number(node, "min_thickness")
    return Zone(
        net=net,
        name=value(node, "name", "") or "",
        layers=layers,
        outline=_points(outline) if outline else (),
        fills=tuple(fills),
        fill_enabled=fill is not None and len(fill) > 1 and fill[1] == "yes",
        is_teardrop=bool(attributes and child(attributes, "teardrop")),
        clearance=0.5 if clearance is None else clearance,
        min_thickness=0.25 if thickness is None else thickness,
    )


def _property(node: Node, name: str) -> str:
    for item in children(node, "property"):  # KiCad 8 and newer
        if len(item) > 2 and item[1] == name:
            return str(item[2])
    for item in children(node, "fp_text"):  # KiCad 6 and 7
        if len(item) > 2 and item[1] == name.lower():
            return str(item[2])
    return ""


def _footprint(node: Node, nets: _Nets, copper: list[str]) -> Footprint:
    at = child(node, "at")
    origin = _xy(at)
    angle = float(at[3]) if at and len(at) > 3 else 0.0
    ref = _property(node, "Reference")
    pads = tuple(_pad(pad, nets, copper, origin, angle, ref) for pad in children(node, "pad"))
    return Footprint(
        ref=ref,
        value=_property(node, "Value"),
        library_id=str(node[1]) if len(node) > 1 and type(node[1]) is not list else "",
        at=origin,
        angle=angle,
        layer=value(node, "layer", "") or "",
        pads=pads,
        fitted="dnp" not in (child(node, "attr") or []),
        body=_body(node, origin, angle),
    )


def _body(node: Node, origin: Point, angle: float) -> tuple[Point, ...]:
    """The box around the part's drawing on the Fab layer, or around its pads if it has none."""
    points = [
        point for item in node
        if type(item) is list and item and str(item[0]).startswith("fp_")
        and item[0] not in ("fp_text", "fp_text_box") and value(item, "layer") in FAB_LAYERS
        for point in _shape_points(item)
    ]
    if len(points) < 2:
        for pad in children(node, "pad"):
            (x, y), (w, h) = _xy(child(pad, "at")), _xy(child(pad, "size"))
            # The angle in the file is that of the pad on the board, so take off the part's own.
            at = child(pad, "at")
            turned = (float(at[3]) if len(at) > 3 and type(at[3]) is not list else 0.0) - angle
            points += [
                (x + dx, y + dy) for dx, dy in (
                    rotate(sx * w / 2, sy * h / 2, turned) for sx in (-1, 1) for sy in (-1, 1)
                )
            ]
    if not points:
        return ()
    xs, ys = [x for x, _ in points], [y for _, y in points]
    corners = [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys))]
    return tuple(
        (origin[0] + dx, origin[1] + dy) for dx, dy in (rotate(x, y, angle) for x, y in corners)
    )


def _pad(
    node: Node, nets: _Nets, copper: list[str], origin: Point, footprint_angle: float, ref: str
) -> Pad:
    at = child(node, "at")
    local = _xy(at)
    # The pad position is relative to the footprint, but its angle is already absolute.
    angle = float(at[3]) if at and len(at) > 3 and type(at[3]) is not list else 0.0
    dx, dy = rotate(*local, footprint_angle)
    drill_node = child(node, "drill")
    drill = 0.0
    if drill_node:
        sizes = [float(v) for v in drill_node[1:] if type(v) is not list and v != "oval"]
        drill = max(sizes, default=0.0)
        offset = child(drill_node, "offset")
        if offset:
            ox, oy = rotate(*_xy(offset), angle)
            dx, dy = dx + ox, dy + oy
    return Pad(
        number=str(node[1]),
        net=nets.name(node),
        at=(origin[0] + dx, origin[1] + dy),
        size=_xy(child(node, "size")),
        shape=str(node[3]) if len(node) > 3 else "rect",
        angle=angle,
        layers=_layers_of(node, copper),
        drill=drill,
        footprint=ref,
        kind=value(node, "pintype", "") or "",
        function=value(node, "pinfunction", "") or "",
    )


def _shape_points(node: Node) -> tuple[Point, ...]:
    """Outline of a drawing item (line, rectangle, circle, arc or polygon)."""
    kind = node[0].split("_", 1)[-1]
    if kind == "line":
        return _xy(child(node, "start")), _xy(child(node, "end"))
    if kind == "rect":
        (x1, y1), (x2, y2) = _xy(child(node, "start")), _xy(child(node, "end"))
        return (x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)
    if kind == "circle":
        (cx, cy), (ex, ey) = _xy(child(node, "center")), _xy(child(node, "end"))
        return tuple(circle_points((cx, cy), ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5))
    if kind == "arc" and child(node, "mid"):
        return tuple(arc_points(*(_xy(child(node, key)) for key in ("start", "mid", "end"))))
    if kind in ("poly", "curve"):
        points = _points(node)
        return (*points, points[0]) if kind == "poly" and points else points
    return ()


def _graphic(node: Node, nets: _Nets, board: Board) -> None:
    layer = value(node, "layer", "") or ""
    if layer == "Edge.Cuts":
        points = _shape_points(node)
        if len(points) >= 2:
            board.edge_paths.append(points)
    elif layer in board.copper_layers and node[0] in ("gr_poly", "gr_rect"):
        fill = child(node, "fill")
        net = nets.name(node)
        points = _shape_points(node)
        if net and fill and fill[1:2] in (["yes"], ["solid"]) and len(points) >= 3:
            board.copper_shapes.append(CopperPolygon(net=net, layer=layer, points=points))


def _footprint_edges(node: Node) -> list[tuple[Point, ...]]:
    """Board-edge lines drawn inside a footprint, moved to board coordinates."""
    at = child(node, "at")
    (x0, y0), angle = _xy(at), float(at[3]) if at and len(at) > 3 else 0.0
    paths = []
    for item in node:
        is_drawing = type(item) is list and item and str(item[0]).startswith("fp_")
        if is_drawing and value(item, "layer") == "Edge.Cuts":
            moved = [rotate(x, y, angle) for x, y in _shape_points(item)]
            if len(moved) >= 2:
                paths.append(tuple((x0 + x, y0 + y) for x, y in moved))
    return paths


__all__ = ["BoardError", "load_board"]
