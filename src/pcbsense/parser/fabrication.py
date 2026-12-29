"""Turns the files that go to a board maker (Gerber, drill, netlist) into a Board.

1. Look at every file and find out what it is (`layers.py`).
2. Read what each copper layer draws, and take away what is rubbed out later.
3. Read the holes, and check that they really hit the pads.
4. Join the copper into nets and give them names (`nets.py`).
5. Write it all down as tracks, vias, pads and areas, so that the same checks can run.
"""

from __future__ import annotations

import bisect
import io
import itertools
import math
import re
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath

import numpy as np
import shapely
from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.geometry.base import BaseGeometry

from pcbsense.geometry import (
    arc_points,
    outline_from_paths,
    pad_shape,
    polygon_from_ring,
    polygon_parts,
    polygons_only,
)
from pcbsense.model import (
    Board,
    CopperPolygon,
    Footprint,
    Pad,
    StackupLayer,
    Track,
    Via,
)
from pcbsense.parser import drill as drills
from pcbsense.parser import ipc356, layers
from pcbsense.parser.apertures import Aperture
from pcbsense.parser.gerber import Drawn, GerberError, Image, looks_like_gerber, parse_gerber
from pcbsense.parser.kicad import BoardError
from pcbsense.parser.nets import Finder, Piece, find_shift, name_nets, touching

MOST_BYTES = 300 * 1024 * 1024  # unpacked. A small zip can be made to fill a whole disk
MOST_FILES = 500
PLATING_MM = 0.03  # copper on the wall of a hole reaches this far past the drill
# Programs round the end of an arc, so it can miss the start of the next line by a hair. The
# coarsest format in use has steps of 2.5 um (four decimals of an inch), so nothing real is moved.
SNAP_MM = 0.002
VIA_DRILL_MM = 0.6  # if nothing else says it, a round hole up to this size is a via

Files = dict[str, bytes]


# --------------------------------------------------------------------------- getting the files
def unpack(files: Mapping[str, bytes]) -> Files:
    """Open zip files, also zips inside a zip. Nothing is written to the disk."""
    result: Files = {}
    size = 0

    def add(name: str, data: bytes, depth: int) -> None:
        nonlocal size
        if data[:4] == b"PK\x03\x04" and depth < 2:
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for entry in archive.infolist():
                        if entry.is_dir() or "__MACOSX" in entry.filename:
                            continue
                        if size + entry.file_size > MOST_BYTES or len(result) >= MOST_FILES:
                            raise BoardError(f"{name} is too large to open.")
                        with archive.open(entry) as inside:
                            content = inside.read(MOST_BYTES - size + 1)
                        inner = entry.filename.replace("\\", "/")
                        add(f"{name}/{inner}" if depth else inner, content, depth + 1)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError):
                raise BoardError(f"{name} is damaged or locked with a password.") from None
            return
        size += len(data)
        if size > MOST_BYTES or len(result) >= MOST_FILES:
            raise BoardError("These files are too large to open together.")
        result[name] = data

    for name, data in files.items():
        add(name.replace("\\", "/"), data, 0)
    return result


def read_folder(folder: Path) -> Files:
    """The files in a folder and in the folders inside it, two levels deep."""
    found: Files = {}
    total = 0
    for path in sorted([*folder.glob("*"), *folder.glob("*/*"), *folder.glob("*/*/*")]):
        if not path.is_file() or path.name.startswith(".") or path.is_symlink():
            continue
        total += path.stat().st_size
        if total > MOST_BYTES or len(found) >= MOST_FILES:
            raise BoardError(
                f"{folder.name} has too much in it. Give the folder that has only the Gerber files."
            )
        found[path.relative_to(folder).as_posix()] = path.read_bytes()
    return found


def text_of(data: bytes) -> str:
    """The text in a file. Pictures and other binary files give an empty text."""
    if b"\0" in data[:4000]:
        return ""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


# --------------------------------------------------------------------------- the whole job
def load_fabrication(name: str, files: Mapping[str, bytes],
                     chosen: Mapping[str, str] | None = None) -> Board:
    """Read a set of Gerber files. `chosen` says which file is which layer, if the user knows.

    Raises `layers.LayersUnclear` if that has to be asked.
    """
    files = unpack(files)
    chosen = dict(chosen or {})
    texts = {n: text_of(d) for n, d in files.items()}
    job: dict[str, tuple[str, ...]] = {}
    facts: dict = {}
    points: list[ipc356.TestPoint] = []
    numbers: dict[str, int] = {}
    gerbers: dict[str, str] = {}
    excellon: dict[str, str] = {}
    for n, text in texts.items():
        if n.lower().endswith(".gbrjob"):
            job, facts = layers.job_file(text)
        elif looks_like_gerber(text):
            gerbers[n] = text
        elif drills.looks_like_drill(text):
            excellon[n] = text
        elif ipc356.looks_like_netlist(text):
            points += ipc356.parse_ipc356(text)
            numbers |= ipc356.layer_numbers(text)
    if not gerbers:
        raise BoardError(
            "No Gerber files were found here. PCBSense reads a .kicad_pcb file, or the Gerber "
            "files of a board together with its drill files, as a .zip or a folder."
        )
    guesses = {n: layers.identify(n, text, job, numbers) for n, text in gerbers.items()}
    roles = layers.arrange(guesses, _choices(chosen, gerbers))
    builder = _Builder(name, roles, guesses)
    builder.read(gerbers, excellon, {n: c for n, c in chosen.items() if n in excellon})
    return builder.board(points, facts)


def _choices(chosen: Mapping[str, str], gerbers: Mapping[str, str]) -> dict[str, str]:
    """The settings may give only the file's name, without the folder."""
    result = {}
    for given, layer in chosen.items():
        for name in gerbers:
            if given == name or given.lower() == PurePosixPath(name).name.lower():
                result[name] = layer
    return result


class _Builder:
    def __init__(self, name: str, roles: dict[str, str],
                 guesses: Mapping[str, layers.Guess | None]) -> None:
        self.name, self.roles, self.guesses = name, roles, guesses
        order = {layers.TOP: 0, layers.BOTTOM: 1000}
        copper = [r for r in roles.values() if r.endswith(".Cu")]
        self.layers = sorted(copper, key=lambda r: order.get(r) if r in order else int(r[2:-3]))
        self.warnings: list[str] = []
        self.images: dict[str, Image] = {}
        self.holes: list[drills.Hole] = []
        self.edges: list[tuple] = []
        # Side by side: one entry for each piece of copper.
        self.pieces: list[Piece] = []
        self.drawn: list[Drawn | None] = []
        # Pads that are not stamped but painted as an area. Only the netlist knows them.
        self.painted: list[tuple[ipc356.TestPoint, int]] = []

    # ------------------------------------------------------------------------ reading
    def read(self, gerbers: dict[str, str], excellon: dict[str, str],
             chosen: dict[str, str]) -> None:
        drill_images = []
        outlines = []
        for name, text in gerbers.items():
            role = self.roles[name]
            if role == layers.SKIP:
                continue
            try:
                image = parse_gerber(text)
            except GerberError as error:
                raise BoardError(f"{PurePosixPath(name).name} cannot be read: {error}.") from None
            except (ValueError, ArithmeticError, LookupError, TypeError) as error:
                raise BoardError(
                    f"{PurePosixPath(name).name} is damaged, or has a form that PCBSense does "
                    f"not know ({type(error).__name__})."
                ) from None
            if role == layers.OUTLINE:
                outlines.append(image)
            elif role == layers.DRILL:
                drill_images.append((PurePosixPath(name).name, image))
            else:
                self.images[role] = image
        self._outline(outlines)
        for role in self.layers:
            guess = next((self.guesses.get(n) for n, r in self.roles.items() if r == role), None)
            self._copper(role, self.images[role], bool(guess and guess.negative))
        self._drills(drill_images, excellon, chosen)
        unknown = [PurePosixPath(n).name for n, g in self.guesses.items()
                   if g is None and self.roles[n] == layers.SKIP]
        if unknown:
            self.warnings.append(
                f"Not used, because it is not clear what it shows: {', '.join(unknown[:6])}."
            )
        orders = sorted(g.order for n, g in self.guesses.items()
                        if g and g.family == "x2" and g.order and self.roles[n] != layers.SKIP)
        missing = [f"L{n}" for n in range(1, orders[-1] + 1) if n not in orders] if orders else []
        if missing:
            self.warnings.append(
                f"The file of copper layer {', '.join(missing)} is missing. Without it the "
                "checks can be wrong."
            )

    def _outline(self, images: list[Image]) -> None:
        """Find the board's edge. More than one file can look like it, and some have a drawing
        frame around the board. The edge is the smallest closed line with all pads inside."""
        stamps = np.array([d.at for image in self.images.values() for d in image.objects
                           if d.kind == "flash"]).reshape(-1, 2)
        if len(stamps) < 5:  # hardly any pad is stamped, so everything that is drawn counts
            stamps = np.array([p for image in self.images.values() for d in image.objects
                               for p in ((d.at, d.end) if d.kind == "draw" else d.ring or (d.at,))
                               ]).reshape(-1, 2)
        for image in images:
            lines = []
            for d in image.objects:
                if d.kind == "region":
                    lines.append(LineString((*d.ring, d.ring[0])))
                elif d.kind == "draw" and d.at != d.end:
                    lines.append(LineString(arc_points(d.at, d.mid, d.end) if d.mid
                                            else (d.at, d.end)))
            rings = _edge(lines, stamps)
            if rings and (not self.edges or Polygon(rings[0]).area < Polygon(self.edges[0]).area):
                self.edges = rings
        if not self.edges and len(stamps):
            x1, y1, x2, y2 = shapely.multipoints(stamps).bounds
            x1, y1, x2, y2 = x1 - 1, y1 - 1, x2 + 1, y2 + 1
            self.edges = [((x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1))]
            self.warnings.append(
                "No file shows the edge of the board as a closed line. Its size was estimated "
                "from the pads."
            )

    def _copper(self, role: str, image: Image, maybe_negative: bool) -> None:
        layer = self.layers.index(role)
        dark = [(i, d) for i, d in enumerate(image.objects) if d.dark]
        clear = [(i, d) for i, d in enumerate(image.objects) if not d.dark]
        shapes = _shapes([d for _, d in dark])
        cuts = _shapes([d for _, d in clear])
        negative = image.negative
        if maybe_negative and not negative:
            # A plane of Altium is drawn the other way round: what is drawn is the empty part.
            board = outline_from_paths(self.edges)
            area = board.area if board is not None else MultiPoint(
                [d.at for _, d in dark]).envelope.area
            negative = float(shapely.union_all(shapes).area) < 0.5 * area
        if negative:
            self._negative(layer, role, shapes, cuts)
            return
        rubbed: dict[int, list[BaseGeometry]] = defaultdict(list)
        if clear and dark:
            for n, i in Finder(shapes).touched_by(cuts).T:
                if clear[n][0] > dark[i][0]:
                    rubbed[int(i)].append(cuts[n])
        for i, ((_, drawn), shape) in enumerate(zip(dark, shapes, strict=True)):
            if shape.is_empty:
                continue
            later = rubbed.get(i)
            if later:
                left = polygons_only(shape.difference(shapely.union_all(later)))
                # Some programs rub out the middle of a pad, where the drill goes.
                solid = sum(Polygon(p.exterior).area for p in polygon_parts(left))
                whole = 0.9 if drawn.kind == "flash" else 0.98
                if drawn.kind == "region" or solid < whole * shape.area:
                    for part in polygon_parts(left):
                        self._keep(layer, part, drawn.net, None)
                    continue
            self._keep(layer, shape, drawn.net, drawn)

    def _negative(self, layer: int, role: str, shapes: Sequence, cuts: Sequence) -> None:
        board = outline_from_paths(self.edges)
        if board is None:
            raise BoardError(
                f"{role} is drawn as a negative, so the board outline is needed to read it. Add "
                "the file with the outline."
            )
        empty = shapely.union_all(shapes)
        if len(cuts):
            empty = empty.difference(shapely.union_all(cuts))
        for part in polygon_parts(polygons_only(board.difference(empty))):
            self._keep(layer, part, None, None)
        self.warnings.append(
            f"{role} is a plane that is drawn as a negative. PCBSense turned it around."
        )

    def _keep(self, layer: int, shape: BaseGeometry, net: str | None, drawn: Drawn | None) -> None:
        self.pieces.append(Piece(layer, shape, net))
        self.drawn.append(drawn)

    # ------------------------------------------------------------------------ holes
    def _drills(self, images: list[tuple[str, Image]], excellon: dict[str, str],
                chosen: dict[str, str]) -> None:
        outer = {0, len(self.layers) - 1}
        flat = [p.shape for p in self.pieces if p.layer in outer]
        finder = Finder(flat) if flat else None

        def on_copper(holes: list[drills.Hole]) -> float:
            """The share of these holes that hit copper. Up to 400 of them are tried."""
            tried = [h for h in holes if h.plated is not False] or holes
            tried = tried[:: max(1, len(tried) // 400)]
            if finder is None or not tried:
                return 0.0
            spots = [_barrel(h, PLATING_MM) if h.drill < 10 else Point(h.at) for h in tried]
            return len(set(finder.touched_by(spots)[0].tolist())) / len(tried)

        for short, image in images:
            found = drills.from_gerber(image)
            # Without X2 it may also be a drawing of the holes, with a sign for each size.
            if ".FileFunction" in image.attributes or on_copper(found) >= 0.9:
                self.holes += found
            else:
                self.warnings.append(f"Not used, because its holes do not fit the pads: {short}.")
        for name, text in excellon.items():
            if chosen.get(name) == layers.SKIP:
                continue
            raw = drills.parse_excellon(text)
            if not raw.spots:
                continue
            found, fits = drills.place(raw, on_copper)
            short = PurePosixPath(name).name
            if not fits and raw.said:
                found, fits = self._shifted(short, drills.holes(raw, raw.said))
            plated = {h.plated for h in found}
            words = short.lower()
            if plated == {None}:
                if re.search(r"npth|non.?pl|unpl|nplt|npl", words):
                    found = [replace(h, plated=False) for h in found]
                elif re.search(r"pth|plated|(?:^|[^a-z])plt", words):
                    found = [replace(h, plated=True) for h in found]
            if not fits and any(h.plated is not False for h in found):
                self.warnings.append(
                    f"The holes in {short} do not fit the copper, so they were not used. Without "
                    "them PCBSense does not know how the layers are joined."
                )
                continue
            self.holes += found
        # The same holes may come in two files.
        self.holes = list({
            (*(round(v, 2) for v in (*h.at, *(h.end or ()))), h.span): h for h in self.holes
        }.values())
        self.holes = [
            h if h.plated is not None else replace(h, plated=self._has_ring(h, finder))
            for h in self.holes
        ]
        if not images and not excellon and len(self.layers) > 1:
            self.warnings.append(
                "There is no drill file, so PCBSense does not know how the layers are joined. "
                "Add it to get complete results."
            )

    def _shifted(self, name: str, holes: list[drills.Hole]) -> tuple[list[drills.Hole], bool]:
        """Try the holes with another zero point."""
        points = np.array([h.at for h in holes if h.plated is not False and h.end is None])
        (dx, dy), share = find_shift(points, self._centres()) if len(points) else ((0, 0), 0.0)
        if share < 0.9:
            return holes, False
        self.warnings.append(
            f"The holes in {name} were measured from another zero point. PCBSense moved them by "
            f"{dx:.2f}, {-dy:.2f} mm, so that they fit the pads."
        )
        return [replace(h, at=(h.at[0] + dx, h.at[1] + dy),
                        end=(h.end[0] + dx, h.end[1] + dy) if h.end else None)
                for h in holes], True

    def _centres(self) -> np.ndarray:
        """The middle of every stamped pad."""
        found = {(round(d.at[0], 4), round(d.at[1], 4)) for d in self.drawn
                 if d is not None and d.kind == "flash"}
        return np.array(sorted(found)).reshape(-1, 2)

    @staticmethod
    def _has_ring(hole: drills.Hole, finder: Finder | None) -> bool:
        """A hole with copper all around it on an outer layer is plated."""
        if finder is None:
            return False
        ring = _barrel(hole, 0.05).exterior
        near = finder.touched_by([ring])[1]
        if any(finder.shapes[i].covers(ring) for i in near):
            return True
        return len(near) > 1 and shapely.union_all(
            [shapely.clip_by_rect(finder.shapes[i], *ring.buffer(0.1).bounds) for i in near]
        ).covers(ring)

    def _span(self, hole: drills.Hole) -> range:
        if hole.span is None:
            return range(len(self.layers))
        first, last = sorted(hole.span)
        return range(max(0, first - 1), min(len(self.layers), last))

    # ------------------------------------------------------------------------ names
    def _use_netlist(self, points: list[ipc356.TestPoint]) -> dict[int, tuple[str, str, str]]:
        """Give names to the copper under the points. Returns the pins, by piece."""
        last = len(self.layers) - 1
        finders = {}
        for layer in {0, last}:
            members = [i for i, p in enumerate(self.pieces) if p.layer == layer]
            finders[layer] = (members, Finder([self.pieces[i].shape for i in members]))

        def hits(sample: list[ipc356.TestPoint]) -> list[tuple[int, int]]:
            """Pairs of a point and the piece of copper that it lands on."""
            # A little larger than a point, because the numbers of both files are rounded.
            spots = [Point(p.at).buffer(0.01, 2) for p in sample]
            return [
                (int(n), members[i])
                for layer, (members, finder) in finders.items()
                for n, i in finder.touched_by(spots).T
                if sample[n].side == 0 or (sample[n].side == 1) == (layer == 0) or last == 0
            ]

        def moved(scale: float, dx: float, dy: float) -> list[ipc356.TestPoint]:
            return [replace(p, at=(p.at[0] * scale + dx, p.at[1] * scale + dy),
                            size=(p.size[0] * scale, p.size[1] * scale)) for p in points]

        def share(tried: list[ipc356.TestPoint]) -> float:
            some = tried[:: max(1, len(tried) // 400)]
            return len({n for n, _ in hits(some)}) / len(some)

        # As written. If it does not fit: in the other unit, or from another zero point.
        fitting = points
        if share(points) < 0.9:
            # Pads can also be painted as small areas. Their middle does the same.
            painted = [d.shape().centroid for d in self.drawn if d is not None
                       and d.kind == "region" and len(d.ring) < 200]
            centres = np.array(sorted(
                {tuple(c) for c in self._centres().round(4)}
                | {(round(h.at[0], 4), round(h.at[1], 4)) for h in self.holes}
                | {(round(c.x, 4), round(c.y, 4)) for c in painted if not c.is_empty}
            )).reshape(-1, 2)
            fitting = None
            for scale in (1.0, 1 / 2.54, 2.54):
                if scale != 1.0 and share(moved(scale, 0, 0)) >= 0.9:
                    fitting = moved(scale, 0, 0)
                    break
                places = np.array([p.at for p in points]) * scale
                (dx, dy), landed = find_shift(places, centres)
                if landed >= 0.8 and share(moved(scale, dx, dy)) >= 0.9:
                    fitting = moved(scale, dx, dy)
                    break
        if fitting is None:
            self.warnings.append(
                "The netlist does not fit the copper, so its names were not used. Write the "
                "Gerber files and the netlist again, from the same board."
            )
            return {}
        pins: dict[int, tuple[str, str, str]] = {}
        stamped, painted = set(), defaultdict(list)
        for n, i in hits(fitting):
            point, piece, drawn = fitting[n], self.pieces[i], self.drawn[i]
            if piece.net is None and point.net:
                piece.net = point.net
            if drawn is not None and drawn.kind == "flash" and math.dist(drawn.at, point.at) < 0.1:
                stamped.add(n)
                if point.part:
                    pins[i] = (point.part, point.pin, "")
            elif point.part and point.size[0] > 0:
                painted[n].append(i)
        self.painted = [
            (self._turned(fitting[n], shapely.union_all([self.pieces[i].shape for i in under])),
             self.pieces[under[0]].layer)
            for n, under in painted.items() if n not in stamped
        ]
        return pins

    @staticmethod
    def _turned(point: ipc356.TestPoint, copper: BaseGeometry) -> ipc356.TestPoint:
        """Programs do not agree which way an angle goes. KiCad writes it the other way round.
        So the copper decides."""
        if point.turn % 90 == 0 or not point.size[1]:
            return point
        both = [replace(point, turn=turn) for turn in (point.turn, -point.turn % 360)]
        return max(both, key=lambda p: pad_shape(p.at, p.size, "rect", p.turn)
                   .intersection(copper).area)

    # ------------------------------------------------------------------------ the board
    def board(self, points: list[ipc356.TestPoint], facts: dict) -> Board:
        if not self.pieces:
            raise BoardError("The copper files are empty.")
        pins = {i: d.pin for i, d in enumerate(self.drawn) if d is not None and d.pin}
        had_names = any(p.net for p in self.pieces)
        if points and any(p.net is None for p in self.pieces):
            pins = self._use_netlist(points) | pins
        made_up: set[str] = set()
        if any(p.net is None for p in self.pieces):
            plated = [(_barrel(h, PLATING_MM), self._span(h)) for h in self.holes if h.plated]
            pads = [d is not None and d.kind == "flash" for d in self.drawn]
            names, made_up, mixed = name_nets(self.pieces, touching(self.pieces, plated), pads)
            if mixed:
                first = ", ".join(mixed[0][:3])
                more = f" There are {len(mixed)} such places." if len(mixed) > 1 else ""
                self.warnings.append(
                    f"Copper with different names is joined: {first}. It may be on purpose (a "
                    f"net tie), or a short.{more}"
                )
        else:
            names = [p.net or "" for p in self.pieces]
        if made_up and not had_names and not any(p.net for p in self.pieces):
            self.warnings.append(
                "These files do not say what the nets are called, so PCBSense numbered them. "
                "Say which copper is ground, or export again with names: as Gerber X2, or with "
                "an IPC-D-356 netlist beside the Gerber files."
            )
        thickness, stackup = _stackup(facts, self.layers)
        board = Board(
            path=Path(self.name), format_version=0, generator=self._program(facts),
            thickness=thickness, copper_layers=self.layers, nets=[],
            edge_paths=self.edges, stackup=stackup, warnings=self.warnings,
            from_gerber=True, unnamed=frozenset(made_up),
        )
        used = self._vias_and_pads(board, names, pins)
        self._join_ends()
        for i, (piece, drawn) in enumerate(zip(self.pieces, self.drawn, strict=True)):
            layer = self.layers[piece.layer]
            if i in used:
                continue
            if drawn is not None and drawn.kind == "draw":
                board.tracks.append(Track(
                    names[i], layer, _width(drawn), drawn.at, drawn.end, drawn.mid
                ))
                continue
            for part in polygon_parts(piece.shape):
                board.copper_shapes.append(CopperPolygon(
                    names[i], layer, tuple(part.exterior.coords[:-1]),
                    tuple(tuple(ring.coords[:-1]) for ring in part.interiors),
                ))
        board.nets = list(dict.fromkeys(n for n in names if n))
        return board

    def _join_ends(self) -> None:
        """Make line ends that nearly touch the same point, so that a track is one line."""
        by_layer: dict[int, list[int]] = defaultdict(list)
        for i, drawn in enumerate(self.drawn):
            if drawn is not None and drawn.kind == "draw":
                by_layer[self.pieces[i].layer].append(i)
        for members in by_layer.values():
            places = sorted({p for i in members for p in (self.drawn[i].at, self.drawn[i].end)})
            spots = shapely.points(places)
            a, b = shapely.STRtree(spots).query(spots, predicate="dwithin", distance=SNAP_MM)
            first = np.arange(len(places))
            np.minimum.at(first, a, b)
            for i in members if (first != np.arange(len(places))).any() else ():
                drawn = self.drawn[i]
                ends = [places[first[bisect.bisect_left(places, p)]]
                        for p in (drawn.at, drawn.end)]
                if ends[0] != ends[1]:
                    self.drawn[i] = replace(drawn, at=ends[0], end=ends[1])

    def _program(self, facts: dict) -> str:
        said = next((i.attributes[".GenerationSoftware"] for i in self.images.values()
                     if ".GenerationSoftware" in i.attributes), ())
        return "Gerber files" + (f" from {' '.join(said[:1] + said[2:3])}" if said else "")

    def _vias_and_pads(self, board: Board, names: list[str],
                       pins: dict[int, tuple[str, str, str]]) -> set[int]:
        """Stamps become vias and pads. Returns the pieces that were used up."""
        used: set[int] = set()
        parts: dict[str, list[Pad]] = defaultdict(list)
        stamps = [i for i, d in enumerate(self.drawn) if d is not None and d.kind == "flash"]
        tree = shapely.STRtree([Point(self.drawn[i].at) for i in stamps]) if stamps else None
        every: dict[int, list[int]] = defaultdict(list)  # all copper by layer, for bare holes
        for i, piece in enumerate(self.pieces):
            every[piece.layer].append(i)
        finders = {layer: Finder([self.pieces[i].shape for i in members])
                   for layer, members in every.items()}

        for hole in self.holes:
            span = self._span(hole)
            if not hole.plated or not len(span):
                continue
            middle = hole.at if hole.end is None else (
                (hole.at[0] + hole.end[0]) / 2, (hole.at[1] + hole.end[1]) / 2)
            found = [
                stamps[n] for n in (tree.query(Point(middle), predicate="dwithin", distance=0.05)
                                    if tree else ())
                if self.pieces[stamps[n]].layer in span and stamps[n] not in used
            ]
            pinned = next((pins[i] for i in found if i in pins), None)
            roles = {self.drawn[i].role for i in found}
            is_via = hole.end is None and (
                hole.use == "via" or "ViaPad" in roles
                or (pinned is None and hole.use != "pin" and "ComponentPad" not in roles
                    and hole.drill <= VIA_DRILL_MM)
            )
            names_layers = tuple(self.layers[n] for n in span)
            if is_via:
                # A via in the middle of a large pad must not swallow that pad.
                own = [i for i in found if i not in pins and self.drawn[i].role in ("ViaPad", "")
                       and max(self.drawn[i].aperture.size) <= max(4 * hole.drill, 1.2)]
                net = next((names[i] for i in own if names[i]), None)
                if net is None:
                    net = self._net_at(hole, span, every, finders, names)
                size = min((min(self.drawn[i].aperture.size) for i in own),
                           default=hole.drill + 2 * PLATING_MM)
                board.vias.append(Via(net, hole.at, size, hole.drill, names_layers))
                used.update(own)
                continue
            length = hole.drill + (math.dist(hole.at, hole.end) if hole.end else 0.0)
            if found:
                first = min(found, key=lambda i: self.pieces[i].layer)
                pad = _pad(self.drawn[first], names[first], names_layers, pinned, length)
                same = [i for i in found
                        if self.drawn[i].aperture.kind == self.drawn[first].aperture.kind]
                used.update(same)
            else:
                net = self._net_at(hole, span, every, finders, names)
                size = (hole.drill + 2 * PLATING_MM,) * 2
                pad = Pad("", net, middle, size, "circle", 0.0, names_layers, length)
            parts[pad.footprint].append(pad)

        for i in stamps:
            if i in used:
                continue
            drawn = self.drawn[i]
            layer = self.layers[self.pieces[i].layer]
            pad = _pad(drawn, names[i], (layer,), pins.get(i))
            if pad is None:  # an odd shape: keep it as an area
                continue
            used.add(i)
            parts[pad.footprint].append(pad)
        for point, layer in self.painted:
            w, h = point.size[0], point.size[1] or point.size[0]
            on = tuple(self.layers) if point.side == 0 else (self.layers[layer],)
            parts[point.part].append(Pad(
                point.pin, point.net, point.at, (w, h), "rect" if point.size[1] else "circle",
                point.turn, on, footprint=point.part,
            ))
        for ref, pads in parts.items():
            board.footprints.append(_part(ref, pads))
        return used

    def _net_at(self, hole: drills.Hole, span: range, every: dict[int, list[int]],
                finders: dict[int, Finder], names: list[str]) -> str:
        barrel = _barrel(hole, PLATING_MM)
        for layer in span:
            if layer in finders:
                for n in finders[layer].touched_by([barrel])[1]:
                    if names[every[layer][n]]:
                        return names[every[layer][n]]
        return ""


# --------------------------------------------------------------------------- small helpers
def _edge(lines: list[LineString], stamps: np.ndarray) -> list[tuple]:
    """The edge of the board and its cut-outs, from everything drawn on an outline layer.

    Around it there may be a drawing frame. So the edge is the smallest closed line that has
    the pads inside (98 % of them, because connectors can hang over the edge).
    """
    if not lines:
        return []
    joined = shapely.union_all(shapely.set_precision(np.array(lines, dtype=object), 0.01))
    faces = polygon_parts(shapely.polygonize([joined]))
    if not faces:
        return []
    filled = shapely.polygons(shapely.get_exterior_ring(np.array(faces, dtype=object)))
    # Lines inside the board, such as a V-cut, split it. Then the pieces together are the board.
    whole = [Polygon(p.exterior) for p in polygon_parts(shapely.union_all(filled))]
    choices = sorted([*filled, *whole], key=lambda p: p.area)
    pads = shapely.points(stamps)
    box = shapely.multipoints(stamps).envelope.area if len(stamps) else 0.0
    for ring in choices:
        if ring.area < 0.7 * box:
            continue
        shapely.prepare(ring)
        if len(stamps) and shapely.covers(ring, pads).mean() < 0.98:
            continue
        inner = filled[(shapely.area(filled) > 1.0) & (shapely.area(filled) < 0.5 * ring.area)]
        inner = inner[shapely.contains(ring, inner)]
        holes = [p for p in inner if not shapely.covers(p, pads).any()]
        return [tuple(ring.exterior.coords), *(tuple(p.exterior.coords) for p in holes)]
    return []


def _barrel(hole: drills.Hole, extra: float) -> Polygon:
    shape = Point(hole.at) if hole.end is None else LineString([hole.at, hole.end])
    return shape.buffer(max(hole.drill / 2 + extra, 0.01), 8)


def _shapes(drawn: Sequence[Drawn]) -> np.ndarray:
    """The outlines of many things at once. Round lines are made together, which is fast."""
    result = np.empty(len(drawn), dtype=object)
    lines, widths, where = [], [], []
    for i, d in enumerate(drawn):
        if d.kind != "draw":
            result[i] = d.shape()
        elif d.aperture.kind == "circle":
            points = arc_points(d.at, d.mid, d.end) if d.mid else [d.at, d.end]
            lines.append(LineString(points))
            widths.append(max(d.aperture.size[0] / 2, 1e-4))
            where.append(i)
        else:  # a square pen: everything between its first and last place
            points = arc_points(d.at, d.mid, d.end) if d.mid else [d.at, d.end]
            stamps = [shapely.affinity.translate(d.aperture.shape, *p) for p in points]
            result[i] = shapely.union_all([
                shapely.union(a, b).convex_hull
                for a, b in itertools.pairwise(stamps)
            ])
    if lines:
        # A line of length 0 is a dot. Shapely needs a point for that.
        made = np.array([Point(line.coords[0]) if line.length == 0 else line for line in lines],
                        dtype=object)
        result[np.array(where)] = shapely.buffer(made, np.array(widths), quad_segs=8)
    return result


def _width(drawn: Drawn) -> float:
    """How wide a line is. With a square pen it depends on the direction."""
    w, h = drawn.aperture.size
    dx, dy = abs(drawn.end[0] - drawn.at[0]), abs(drawn.end[1] - drawn.at[1])
    length = math.hypot(dx, dy)
    if drawn.aperture.kind == "circle" or drawn.mid or not length:
        return min(w, h)
    return min(w * dy / length + h * dx / length, max(w, h))


_boxes: dict[int, tuple[Aperture, tuple]] = {}


def _box(aperture: Aperture) -> tuple | None:
    """Centre, size and angle of the smallest box around a stamp, and what kind of pad it is.
    None if the box would show much more copper than there is."""
    known = _boxes.get(id(aperture))
    if known and known[0] is aperture:
        return known[1]
    shape, answer = aperture.shape, None
    w, h = aperture.size
    solid = shapely.union_all([Polygon(p.exterior) for p in polygon_parts(shape)])
    if not solid.is_empty and min(w, h) > 0:
        if abs(w - h) < 0.02 * w and 0.88 < solid.area / (math.pi / 4 * w * h) < 1.07:
            # Eagle draws round pads as octagons.
            centre = solid.envelope.centroid
            answer = ("circle", (centre.x, centre.y), (w, w), 0.0)
        else:
            corners = shapely.oriented_envelope(solid).exterior.coords
            a, b, c = corners[0], corners[1], corners[2]
            size = (math.dist(a, b), math.dist(b, c))
            angle = math.degrees(math.atan2(a[1] - b[1], b[0] - a[0])) % 180
            if abs(angle - 90) < 0.01:
                size, angle = size[::-1], 0.0
            if min(size) > 0 and solid.area / (size[0] * size[1]) > 0.7:
                centre = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
                answer = ("rect", centre, size, 0.0 if angle > 179.99 else round(angle, 3))
    if len(_boxes) > 5000:
        _boxes.clear()
    _boxes[id(aperture)] = (aperture, answer)
    return answer


def _pad(drawn: Drawn, net: str, on: tuple[str, ...], pin: tuple[str, str, str] | None,
         hole: float = 0.0) -> Pad | None:
    part, number, function = pin or ("", "", "")
    aperture = drawn.aperture
    if aperture.kind == "other":
        box = _box(aperture)
        if box is None:
            if not hole:
                return None
            box = ("circle", (0.0, 0.0), (min(aperture.size),) * 2, 0.0)
        kind, (dx, dy), size, angle = box
        at = (drawn.at[0] + dx, drawn.at[1] + dy)
    else:
        kind, at, size, angle = aperture.kind, drawn.at, aperture.size, 0.0
    return Pad(number, net, at, size, kind, angle, on, hole, part, "", function)


def _part(ref: str, pads: list[Pad]) -> Footprint:
    """A part is only known by its pads. Its body is taken as the box around them."""
    if not ref:
        return Footprint("", "", "", (0.0, 0.0), 0.0, layers.TOP, tuple(pads))
    xs = [p.at[0] + s * max(p.size) / 2 for p in pads for s in (-1, 1)]
    ys = [p.at[1] + s * max(p.size) / 2 for p in pads for s in (-1, 1)]
    x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
    back = all(p.layers == (layers.BOTTOM,) for p in pads if len(p.layers) == 1) and any(
        len(p.layers) == 1 for p in pads)
    return Footprint(
        ref, "", "", ((x1 + x2) / 2, (y1 + y2) / 2), 0.0,
        layers.BOTTOM if back else layers.TOP, tuple(pads),
        body=((x1, y1), (x2, y1), (x2, y2), (x1, y2)),
    )


def _stackup(facts: dict, copper: list[str]) -> tuple[float | None, list[StackupLayer]]:
    """Thickness of the board and its layers, from a .gbrjob file."""
    general = facts.get("GeneralSpecs") if isinstance(facts, dict) else None
    thickness = general.get("BoardThickness") if isinstance(general, dict) else None
    thickness = float(thickness) if isinstance(thickness, int | float) and thickness > 0 else None
    entries = [e for e in facts.get("MaterialStackup") or [] if isinstance(e, dict)]
    if sum(e.get("Type") == "Copper" for e in entries) != len(copper):
        return thickness, []
    names = iter(copper)
    result = []
    for entry in entries:
        kind = str(entry.get("Type", ""))
        size = entry.get("Thickness")
        size = float(size) if isinstance(size, int | float) else None
        if kind == "Copper":
            result.append(StackupLayer(next(names), "copper", size))
        elif kind == "Dielectric":
            result.append(StackupLayer(str(entry.get("Name", "")), "core", size))
    return thickness, result


# --------------------------------------------------------------------------- names by the user
def rename(board: Board, names: Mapping[str, Sequence[str]]) -> Board:
    """Give names to numbered copper. `names` maps a name to places such as "B.Cu 12.5 30.1",
    with X and Y as the Gerber files have them."""
    if not names:
        return board
    new: dict[str, str] = {}
    missed = []
    shapes: dict[str, tuple[list[str], shapely.STRtree]] = {}
    for name, places in names.items():
        for place in places:
            layer, x, y = parse_place(place)
            if layer not in shapes:
                shapes[layer] = _copper_of(board, layer)
            nets, tree = shapes[layer]
            spot = Point(x, -y)
            hits = tree.query(spot, predicate="dwithin", distance=0.02) if nets else ()
            found = next((nets[i] for i in hits if nets[i]), None)
            if found is None:
                missed.append(f"{name} ({place})")
            else:
                new[found] = name
    warnings = list(board.warnings)
    if missed:
        warnings.append(f"There is no copper at the place given for {', '.join(missed)}.")
    if not new:
        return replace(board, warnings=warnings)

    def named(thing):
        return replace(thing, net=new[thing.net]) if thing.net in new else thing

    return replace(
        board,
        nets=list(dict.fromkeys(new.get(n, n) for n in board.nets)),
        tracks=[named(t) for t in board.tracks],
        vias=[named(v) for v in board.vias],
        copper_shapes=[named(s) for s in board.copper_shapes],
        footprints=[replace(f, pads=tuple(named(p) for p in f.pads)) for f in board.footprints],
        warnings=[w for w in warnings if not w.startswith("These files do not say what the nets")],
        unnamed=board.unnamed - set(new),
    )


def largest_unnamed(board: Board) -> tuple[str, str, float] | None:
    """The numbered net with the most copper on one layer: its name, a place on it for the
    settings file, and its area in mm². On most boards this is ground, but the user must say so.
    """
    best = None
    for shape in board.copper_shapes:
        if shape.net in board.unnamed:
            polygon = (Polygon(shape.points, shape.holes) if shape.holes
                       else polygon_from_ring(shape.points))
            if best is None or polygon.area > best[2]:
                best = (shape.net, shape.layer, polygon.area, polygon)
    if best is None:
        return None
    net, layer, area, polygon = best
    return net, place_on(polygon, layer), area


def place_on(shape: BaseGeometry, layer: str) -> str:
    """Words for a place well inside this copper, so that rounding does not miss it."""
    part = max(polygon_parts(shape), key=lambda p: p.area)
    for shrink in (1.0, 0.3, 0.1):
        inner = part.buffer(-shrink)
        if not inner.is_empty:
            part = max(polygon_parts(inner), key=lambda p: p.area)
            break
    spot = part.representative_point()
    return f"{layer} {spot.x:.2f} {0.0 - spot.y:.2f}"


def parse_place(text: str) -> tuple[str, float, float]:
    found = re.fullmatch(r"\s*(\S+)\s+([+-]?[\d.]+)[\s,]+([+-]?[\d.]+)\s*", text)
    try:
        return found.group(1), float(found.group(2)), float(found.group(3))
    except (AttributeError, ValueError):
        raise BoardError(
            f'"{text}" is not a place on the board. Write layer, X and Y, e.g. "B.Cu 12.5 30.1".'
        ) from None


def _copper_of(board: Board, layer: str) -> tuple[list[str], shapely.STRtree]:
    from pcbsense.copper import track_line

    found = [(t.net, track_line(t).buffer(t.width / 2)) for t in board.tracks if t.layer == layer]
    found += [(v.net, Point(v.at).buffer(v.size / 2)) for v in board.vias if layer in v.layers]
    found += [(p.net, pad_shape(p.at, p.size, p.shape, p.angle)) for p in board.pads
              if layer in p.layers]
    found += [(s.net, Polygon(s.points, s.holes) if s.holes else polygon_from_ring(s.points))
              for s in board.copper_shapes if s.layer == layer]
    return [net for net, _ in found], shapely.STRtree([shape for _, shape in found])
