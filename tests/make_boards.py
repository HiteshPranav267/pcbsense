"""Writes the small test boards in tests/boards.

Run `uv run python tests/make_boards.py` after changing it.

Every board is 60 x 40 mm with its corner at (0, 0). Unless stated, one fast track runs
along y = 20 from x = 10 to x = 50 on F.Cu. That makes the right answers easy to work out
by hand. The expected results are in test_ground_gap.py.

The boards that start with `rail_` have one +5V net from J1 to U1 instead. Their answers are in
test_power.py.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Sequence
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

BOARDS = Path(__file__).parent / "boards"
XY = tuple[float, float]
PLANE = box(0.5, 0.5, 59.5, 39.5)


class BoardWriter:
    """Writes KiCad files. `named_nets` picks the KiCad 10 style; otherwise KiCad 9."""

    def __init__(self, layers: Sequence[str] = ("F.Cu", "B.Cu"), named_nets: bool = True) -> None:
        self.layers, self.named = layers, named_nets
        self.nets: list[str] = []
        self.stackup = ""
        self.items: list[str] = []

    def _id(self) -> str:
        # Fixed ids, so that running this script again gives the same files.
        name = f"{len(self.items)}"
        return f'(uuid "{uuid.uuid5(uuid.NAMESPACE_URL, "pcbsense-test-" + name)}")'

    def _net(self, name: str, pad: bool = False) -> str:
        if name not in self.nets:
            self.nets.append(name)
        if self.named:
            return f'(net "{name}")'
        number = self.nets.index(name) + 1
        return f'(net {number} "{name}")' if pad else f"(net {number})"

    def track(self, net: str, *points: XY, layer: str = "F.Cu", width: float = 0.25) -> None:
        for (x1, y1), (x2, y2) in itertools.pairwise(points):
            self.items.append(
                f"(segment (start {x1} {y1}) (end {x2} {y2}) (width {width}) "
                f'(layer "{layer}") {self._net(net)} {self._id()})'
            )

    def arc(self, net: str, start: XY, mid: XY, end: XY, layer: str = "F.Cu") -> None:
        self.items.append(
            f"(arc (start {start[0]} {start[1]}) (mid {mid[0]} {mid[1]}) "
            f'(end {end[0]} {end[1]}) (width 0.25) (layer "{layer}") {self._net(net)} '
            f"{self._id()})"
        )

    def via(self, net: str, at: XY) -> None:
        self.items.append(
            f'(via (at {at[0]} {at[1]}) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") '
            f"{self._net(net)} {self._id()})"
        )

    def header(self, ref: str, at: XY, nets: Sequence[str], pitch: float = 2.54) -> None:
        """A vertical row of through-hole pins."""
        pads = "\n    ".join(
            f'(pad "{i + 1}" thru_hole circle (at 0 {round(i * pitch, 4)}) (size 1.7 1.7) '
            f'(drill 1) (layers "*.Cu" "*.Mask") {self._net(net, pad=True)})'
            for i, net in enumerate(nets)
        )
        self.items.append(
            f'(footprint "Test:Header" (layer "F.Cu") {self._id()} (at {at[0]} {at[1]})\n'
            f'    (property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))\n'
            f'    (property "Value" "Header" (at 0 2 0) (layer "F.Fab"))\n    {pads}\n  )'
        )

    def part(self, ref: str, value: str, at: XY, pads: Sequence[tuple],
             pins: dict[str, tuple[str, str]] | None = None, layer: str = "F",
             fitted: bool = True, body: tuple | None = None, angle: float = 0) -> None:
        """A surface-mount part. Each pad is (x, y, width, height, net), relative to `at`.

        `pins` gives the pin's name and kind for a net, as a schematic would. `body` is the
        box drawn on the Fab layer: left, top, right, bottom.
        """
        def symbol(net: str) -> str:
            name, kind = (pins or {}).get(net, ("", ""))
            return f' (pinfunction "{name}")' * bool(name) + f' (pintype "{kind}")' * bool(kind)

        turn = f" {angle}" if angle else ""
        lines = "\n    ".join(
            f'(pad "{i}" smd rect (at {x} {y}{turn}) (size {w} {h}) '
            f'(layers "{layer}.Cu" "{layer}.Mask")'
            + (f" {self._net(net, pad=True)}{symbol(net)})" if net else ")")
            for i, (x, y, w, h, net) in enumerate(pads, 1)
        )
        self.items.append(
            f'(footprint "Demo:{value}" (layer "{layer}.Cu") {self._id()} '
            f'(at {at[0]} {at[1]}{turn})\n'
            f'    (property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))\n'
            f'    (property "Value" "{value}" (at 0 2 0) (layer "F.Fab"))\n'
            + ("" if fitted else "    (attr smd dnp)\n")
            + (f'    (fp_rect (start {body[0]} {body[1]}) (end {body[2]} '
               f'{body[3]}) (layer "{layer}.Fab"))\n' if body else "")
            + f"    {lines}\n  )"
        )

    def zone(self, net: str, layer: str, copper: Polygon | None, outline: Polygon = PLANE) -> None:
        """`copper` is the fill. None makes an unfilled zone."""
        def pts(ring: Sequence[XY]) -> str:
            return " ".join(f"(xy {round(x, 4)} {round(y, 4)})" for x, y in ring)

        fill = ""
        if copper is not None:
            fill = f'(filled_polygon (layer "{layer}") (pts {pts(fracture(copper))}))'
        self.items.append(
            f'(zone {self._net(net)} (layer "{layer}") {self._id()} (hatch edge 0.5)\n'
            "    (connect_pads (clearance 0.5)) (min_thickness 0.25)\n"
            "    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))\n"
            f"    (polygon (pts {pts(outline.exterior.coords[:-1])}))\n    {fill}\n  )"
        )

    def save(self, name: str) -> None:
        number = {"F.Cu": 0, "B.Cu": 2, "In1.Cu": 4, "In2.Cu": 6}
        layers = " ".join(f'({number[layer]} "{layer}" signal)' for layer in self.layers)
        version, saved_by = (20260206, "10.0") if self.named else (20241229, "9.0")
        nets = "" if self.named else "\n  ".join(
            ['(net 0 "")', *(f'(net {i} "{n}")' for i, n in enumerate(self.nets, 1))]
        ) + "\n  "
        text = (
            f'(kicad_pcb (version {version}) (generator "pcbsense_tests") '
            f'(generator_version "{saved_by}")\n'
            '  (general (thickness 1.6))\n  (paper "A4")\n'
            f'  (layers {layers} (5 "F.SilkS" user) (1 "F.Mask" user) (3 "B.Mask" user) '
            '(25 "Edge.Cuts" user) (35 "F.Fab" user))\n'
            f"{self.stackup}"
            f"  {nets}(gr_rect (start 0 0) (end 60 40) (stroke (width 0.1) (type solid)) "
            '(fill no) (layer "Edge.Cuts") (uuid "11111111-1111-4111-8111-111111111111"))\n  '
            + "\n  ".join(self.items) + "\n)\n"
        )
        (BOARDS / f"{name}.kicad_pcb").write_text(text, encoding="utf-8", newline="\n")


def fracture(shape: Polygon) -> list[XY]:
    """Trace a shape with holes as one ring, joined by zero-width slits, as KiCad does."""
    outer = list(shape.exterior.coords)
    ring = outer[:]
    for hole in shape.interiors:
        ring += [*hole.coords, outer[0]]
    return ring[:-1] if ring[-1] == ring[0] else ring


USB = "/USB_D+"
RAIL = "+5V"
MAIN = ((10.0, 20.0), (50.0, 20.0))
SLOT = box(29.5, 10, 30.5, 28)  # 1 mm wide; ends 10 mm above and 8 mm below the track


def simple(name: str, copper: Polygon | None, **options: bool) -> None:
    board = BoardWriter(**options)
    board.track(USB, *MAIN)
    board.zone("GND", "B.Cu", copper)
    board.save(name)


def make_all() -> None:
    BOARDS.mkdir(exist_ok=True)
    simple("solid_plane", PLANE)
    simple("slot_under_track", PLANE - SLOT)
    simple("slot_under_track_kicad9", PLANE - SLOT, named_nets=False)
    simple("slot_beside_track", PLANE - box(15, 22, 45, 24))
    simple("unfilled_zone", None)

    # A via of another net as close to the track as the 0.2 mm design rule allows.
    board = BoardWriter()
    board.track(USB, *MAIN)
    board.via("/LED", (30, 20.73))
    board.zone("GND", "B.Cu", PLANE - Point(30, 20.73).buffer(0.9))
    board.save("via_clearance_only")

    board = BoardWriter()
    board.track(USB, *MAIN)
    board.track("GND", (10, 25), (50, 25))
    board.save("no_plane")

    # Six header pins whose clearance holes overlap. The track passes between pins 3 and 4.
    board = BoardWriter()
    board.track(USB, *MAIN)
    pins = [(30, 13.65 + 2.54 * i) for i in range(6)]
    board.header("J1", pins[0], [f"/IO{i}" for i in range(6)])
    board.zone("GND", "B.Cu", PLANE - unary_union([Point(p).buffer(0.85 + 0.5) for p in pins]))
    board.save("header_row")

    # Another track routed through the plane, 0.5 mm clearance on each side.
    board = BoardWriter()
    board.track(USB, *MAIN)
    board.track("/LED", (30, 8), (30, 32), layer="B.Cu")
    board.zone("GND", "B.Cu", PLANE - box(29.375, 7.375, 30.625, 32.625))
    board.save("track_in_plane")

    # Both halves of a pair cross one slot: one layout problem, so one finding.
    board = BoardWriter()
    board.track("/USB_D+", *MAIN)
    board.track("/USB_D-", (10, 20.5), (50, 20.5))
    board.zone("GND", "B.Cu", PLANE - SLOT)
    board.save("pair_over_slot")

    # Four layers. The nearest plane is solid +3V3.
    board = BoardWriter(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))
    board.track(USB, *MAIN)
    board.zone("+3V3", "In1.Cu", PLANE)
    board.zone("GND", "In2.Cu", PLANE)
    board.save("power_plane")

    # Ground on the left, +3V3 on the right, 1 mm between them.
    board = BoardWriter()
    board.track(USB, *MAIN)
    left, right = box(0.5, 0.5, 29.5, 39.5), box(30.5, 0.5, 59.5, 39.5)
    board.zone("GND", "B.Cu", left, outline=left)
    board.zone("+3V3", "B.Cu", right, outline=right)
    board.save("split_plane")

    # A quarter circle, centre (20, 30), radius 10, over a hole that covers part of it.
    board = BoardWriter()
    board.arc(USB, (20, 20), (27.071068, 22.928932), (30, 30))
    board.zone("GND", "B.Cu", PLANE - box(24, 10, 40, 25))
    board.save("arc_over_hole")

    # The slot again, with ground copper right beside the track on its own layer.
    board = BoardWriter()
    board.track(USB, *MAIN)
    board.zone("GND", "B.Cu", PLANE - SLOT)
    board.zone("GND", "F.Cu", PLANE - box(9.5, 19.6, 50.5, 20.4))
    board.save("slot_with_ground_beside")

    # A track drawn after the last zone fill: the fill still covers it.
    board = BoardWriter()
    board.track(USB, *MAIN)
    board.track("/LED", (30, 8), (30, 32), layer="B.Cu")
    board.zone("GND", "B.Cu", PLANE)
    board.save("stale_fill")

    make_rails()
    make_capacitors()
    make_solid()
    make_demo()
    make_demo("demo-fixed", fixed=True)
    make_demo_power()


def rail(width: float = 1, height: float = 1, **options) -> BoardWriter:
    """J1 at x = 10 and U1 at x = 50, both on y = 20, with one pad each on +5V."""
    board = BoardWriter(**options)
    board.part("J1", "Supply", (10, 20), [(0, 0, width, height, RAIL)])
    board.part("U1", "Load", (50, 20), [(0, 0, width, height, RAIL)])
    return board


def make_rails() -> None:
    board = rail()
    board.track(RAIL, *MAIN)
    board.save("rail_track")

    # The same way twice: straight, and a second track beside it that is equally long.
    board = BoardWriter()
    board.part("J1", "Supply", (10, 20), [(0, 0, 1, 5, RAIL)])
    board.part("U1", "Load", (50, 20), [(0, 0, 1, 5, RAIL)])
    board.track(RAIL, (10, 19), (50, 19))
    board.track(RAIL, (10, 21), (50, 21))
    board.save("rail_two_tracks")

    # A 1 mm trunk to U1. U2 hangs on a thin branch in the middle.
    board = rail()
    board.track(RAIL, *MAIN, width=1)
    board.track(RAIL, (30, 20), (30, 30), width=0.15)
    board.part("U2", "Small_load", (30, 30), [(0, 0, 1, 1, RAIL)])
    board.save("rail_branch")

    # Half on top, half below, one via in the middle.
    board = rail()
    board.track(RAIL, (10, 20), (30, 20), width=1)
    board.via(RAIL, (30, 20))
    board.track(RAIL, (30, 20), (50, 20), layer="B.Cu", width=1)
    board.header("U3", (50, 20), [RAIL])
    board.save("rail_via")

    # Wide track with a thin neck of 2 mm.
    board = rail()
    board.track(RAIL, (10, 20), (29, 20), width=1)
    board.track(RAIL, (29, 20), (31, 20))
    board.track(RAIL, (31, 20), (50, 20), width=1)
    board.save("rail_neck")

    # An inner layer, reached through the pins of two headers.
    board = BoardWriter(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))
    board.header("J1", (10, 20), [RAIL])
    board.header("U1", (50, 20), [RAIL])
    board.track(RAIL, *MAIN, layer="In1.Cu", width=0.5)
    board.save("rail_inner")

    # A strip of copper, 40 x 10 mm between two pads that are as high as the strip.
    strip = box(10, 15, 50, 25)
    board = rail(1, 10)
    board.zone(RAIL, "F.Cu", strip, outline=strip)
    board.save("rail_zone")

    # The same strip, cut from above and below so that 2 x 2 mm is left in the middle.
    board = rail(1, 10)
    neck = strip - box(29, 14, 31, 19) - box(29, 21, 31, 26)
    board.zone(RAIL, "F.Cu", neck, outline=strip)
    board.save("rail_zone_neck")

    board = rail()
    board.zone(RAIL, "F.Cu", None, outline=strip)
    board.save("rail_unfilled")

    # Nothing meets on a centre line, but the copper overlaps: pad to track, track to track.
    board = rail()
    board.track(RAIL, (10, 20.6), (30, 20.6), width=0.5)
    board.track(RAIL, (30.2, 20.2), (50, 20.2), width=0.5)
    board.save("rail_overlap")

    board = rail()
    board.track(RAIL, (10, 20), (29, 20))
    board.track(RAIL, (31, 20), (50, 20))
    board.save("rail_broken")


def make_solid() -> None:
    """For the 3D view: four layers with known depths, a turned part and one on the back."""
    board = BoardWriter(layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))
    copper, thin, core = "(thickness 0.035)", "(thickness 0.1)", "(thickness 1.2)"
    board.stackup = (
        f'  (setup (stackup (layer "F.Mask" (type "mask") (thickness 0.01))\n'
        f'    (layer "F.Cu" (type "copper") {copper}) (layer "d1" (type "prepreg") {thin})\n'
        f'    (layer "In1.Cu" (type "copper") {copper}) (layer "d2" (type "core") {core})\n'
        f'    (layer "In2.Cu" (type "copper") {copper}) (layer "d3" (type "prepreg") {thin})\n'
        f'    (layer "B.Cu" (type "copper") {copper})))\n'
    )
    board.track(USB, *MAIN)
    board.via(USB, (50, 20))
    board.header("J1", (5, 5), ["GND", USB])
    two = [(-2, 0, 1, 1, USB), (2, 0, 1, 1, "GND")]
    board.part("U1", "Chip", (20, 10), two, body=(-2, -1, 2, 1), angle=90)
    board.part("U2", "Chip", (40, 10), two, layer="B")
    board.part("U3", "Chip", (40, 30), two, fitted=False)
    board.zone("GND", "In1.Cu", PLANE - Point(50, 20).buffer(0.9))
    board.save("solid_stack")


CHIP = {"+3V3": ("VDD", "power_in"), "GND": ("VSS", "power_in")}


def supply(pins: dict[str, tuple[str, str]] = CHIP, ground: str = "GND") -> BoardWriter:
    """U1 has its supply pin at (20, 20) and its ground pin at (20, 17). Pads are 1 x 1 mm."""
    board = BoardWriter()
    board.part("U1", "Chip", (20, 20), [(0, 0, 1, 1, "+3V3"), (0, -3, 1, 1, ground)], pins)
    return board


def capacitor(board: BoardWriter, at: XY, value: str = "100n", ref: str = "C1",
              ground: str = "GND", **options) -> None:
    board.part(ref, value, at, [(0, 0, 1, 1, "+3V3"), (0, -3, 1, 1, ground)], **options)


def make_capacitors() -> None:
    """The answers are in test_decoupling.py."""
    for name, x in (("near", 24), ("far", 40)):
        board = supply()
        capacitor(board, (x, 20))
        board.track("+3V3", (20, 20), (x, 20))
        board.save(f"cap_{name}")

    # Next to the pin, but the track goes a long way around.
    board = supply()
    capacitor(board, (22, 20))
    board.track("+3V3", (20, 20), (20, 30), (22, 30), (22, 20))
    board.save("cap_detour")

    board = supply()
    capacitor(board, (24, 20), "47uF")
    board.track("+3V3", (20, 20), (24, 20))
    board.save("cap_only_large")

    board = supply()
    capacitor(board, (24, 20), fitted=False)
    board.track("+3V3", (20, 20), (24, 20))
    board.save("cap_not_fitted")

    # On the other side of the board, straight under the via.
    board = supply()
    capacitor(board, (22, 20), layer="B")
    board.track("+3V3", (20, 20), (24, 20))
    board.via("+3V3", (24, 20))
    board.track("+3V3", (24, 20), (22, 20), layer="B.Cu")
    board.save("cap_below")

    # Both in one copper area, 30 mm apart.
    board = supply()
    capacitor(board, (50, 20))
    board.zone("+3V3", "F.Cu", box(15, 19, 55, 30), outline=box(15, 19, 55, 30))
    board.save("cap_zone")

    # Two supply pins, 20 mm apart. Only one has a capacitor.
    board = supply()
    board.part("U2", "Big_chip", (20, 30), [(0, 0, 1, 1, "+3V3"), (20, 0, 1, 1, "+3V3")], CHIP)
    capacitor(board, (22, 20))
    capacitor(board, (22, 30), ref="C2")
    board.track("+3V3", (20, 20), (22, 20), (22, 30), (20, 30))
    board.track("+3V3", (22, 30), (40, 30))
    board.save("cap_two_pins")

    # The symbol has pin names but no kinds, as in some converted projects.
    board = supply({"+3V3": ("VCC", "unspecified"), "GND": ("GND", "unspecified")})
    board.save("cap_names_only")

    # The chip's ground is BAT-, and the capacitor goes there.
    board = supply({"+3V3": ("VDD", "power_in"), "BAT-": ("VSS", "power_in")}, ground="BAT-")
    capacitor(board, (24, 20), ground="BAT-")
    board.track("+3V3", (20, 20), (24, 20))
    board.save("cap_own_ground")

    # An op amp between +12V and -12V. VSS is a supply pin here, and has no capacitor.
    board = supply({"+3V3": ("VDD", "power_in"), "-12V": ("VSS", "power_in")}, ground="-12V")
    capacitor(board, (24, 20))
    board.track("+3V3", (20, 20), (24, 20))
    board.save("cap_negative")

    # The supply comes through a 0 ohm resistor. The capacitor is behind it.
    board = supply()
    board.part("R1", "0R", (24, 20), [(0, 0, 1, 1, "+3V3"), (2, 0, 1, 1, "+3V3_MAIN")])
    board.track("+3V3", (20, 20), (24, 20))
    board.save("cap_zero_ohm")

    board = supply()
    capacitor(board, (24, 20))
    board.save("cap_not_joined")


def make_demo_power() -> None:
    """The practice board for supplies: a 5 V LED strip and a radio, both on tracks too thin.

    With 2 A for the strip (J2) and 0.5 A for the radio (U2), +5V gets hot. +3V3 stays cool,
    but its long thin track loses too much voltage. The capacitor for the radio, C2, was put
    next to the regulator. C1 sits right, next to U1.
    """
    board = BoardWriter()
    board.track("+5V", (6, 8), (10, 6), (50, 6), (54, 8), width=0.3)
    board.track("+5V", (6, 8), (3, 11), (3, 25), (6, 28), width=0.6)
    board.track("/LED_DATA", (54, 10.54), (50, 7.6), (24, 7.6), (24, 16), (42.4, 16))
    board.track("+3V3", (12, 28), (12, 35), (56, 35), (56, 20), (53.4, 20), width=0.15)
    board.track("/SD_CLK", (42.4, 20), (30, 20), (30, 24.4))
    board.track("GND", (8, 32), (8, 34))
    board.via("GND", (8, 34))
    board.track("GND", (53.4, 24), (53.4, 26))
    board.via("GND", (53.4, 26))
    board.header("J1", (6, 8), ["+5V", "GND"], pitch=5.08)
    board.header("J2", (54, 8), ["+5V", "/LED_DATA", "GND"])
    board.part("U1", "3V3_Regulator", (9, 30), [
        (-3, -2, 1.4, 1.2, "+5V"), (3, -2, 1.4, 1.2, "+3V3"), (-1, 2, 1.4, 1.2, "GND"),
    ], REGULATOR, body=(-2.4, -3, 2.4, 1.6))
    two = (0, 0, 0.9, 0.9)
    # C1's ground pad is 1.9 mm away, so that the +5V track beside it can be made wider.
    board.part("C1", "10u", (3, 23), [(*two, "+5V"), (1.9, 0, 0.9, 0.9, "GND")],
               body=between(1.9, 0))
    board.track("GND", (4.9, 23), (4.9, 21.4))
    board.via("GND", (4.9, 21.4))
    board.part("C2", "100n", (12, 31), [(*two, "+3V3"), (1.6, 0, 0.9, 0.9, "GND")],
               body=between(1.6, 0))
    board.track("GND", (13.6, 31), (15.2, 31))
    board.via("GND", (15.2, 31))
    board.part("U2", "Radio_module", (47.9, 20), [
        (-5.5, -4, 1.2, 0.8, "/LED_DATA"), (-5.5, 0, 1.2, 0.8, "/SD_CLK"),
        (5.5, 0, 1.2, 0.8, "+3V3"), (5.5, 4, 1.2, 0.8, "GND"),
    ], CHIP, body=(-5, -5.2, 5, 5.2))
    board.part("U3", "SD_card", (30, 25), [(0, -0.6, 0.8, 1.2, "/SD_CLK")])
    holes = [Point(54, 8).buffer(1.35), Point(6, 8).buffer(1.35), Point(54, 10.54).buffer(1.35)]
    board.zone("GND", "B.Cu", PLANE - unary_union(holes))
    board.save("demo-power")


def between(x: float, y: float) -> tuple[float, float, float, float]:
    """The body of a small part whose pads are at (0, 0) and (x, y): 0.8 mm wide, between them."""
    across, along = (0.4 if y else 0), (0.4 if x else 0)
    xs, ys = sorted((0.1 * x, 0.9 * x)), sorted((0.1 * y, 0.9 * y))
    return tuple(round(v, 3) for v in (
        xs[0] - across, ys[0] - along, xs[1] + across, ys[1] + along))


REGULATOR = {
    "/VBUS": ("VIN", "power_in"), "+5V": ("VIN", "power_in"), "+3V3": ("VOUT", "power_out"),
    "GND": ("GND", "power_in"),
}


def make_demo(name: str = "demo", fixed: bool = False) -> None:
    """The example in the README and the manual: two mistakes and one clean clock.

    `fixed` gives the repaired board. The LED sits on the near side of the USB pair, so its
    track no longer cuts the plane, and the zone clearance at the header is 0.2 mm, not 0.5.
    """
    board = BoardWriter()

    # Fast nets. USB crosses the /LED_EN slot, SPI_CLK crosses the header, MCO_CLK is fine.
    board.track("/USB_D+", (4, 12), (22, 12), (26, 16), (52, 16))
    board.track("/USB_D-", (4, 12.5), (21.8, 12.5), (25.8, 16.5), (52, 16.5))
    board.track("/SPI_CLK", (7, 31), (34, 31), (37, 28), (54, 28))
    board.track("/MCO_CLK", (8, 5), (45, 5), (52, 12))

    # /LED_EN dives through the ground plane, except on the repaired board.
    slot = [(36, 7), (36, 21), (40, 25)]
    board.track("/LED_EN", (52, 12.5), (51, 12.5), (45.5, 7), slot[0])
    if fixed:
        resistor, led, led_ground, step = slot[0], (32.5, 7), (29.4, 7), -1.6
    else:
        board.track("/LED_EN", *slot, layer="B.Cu")
        board.track("/LED_EN", slot[-1], (41.5, 25))
        board.via("/LED_EN", slot[0])
        board.via("/LED_EN", slot[-1])
        resistor, led, led_ground, step = (41.5, 25), (45, 25), (48, 25), 1.6

    # Power and the slow signals.
    board.track("/VBUS", (4, 11), (2.2, 11), (2.2, 19), (8, 19), width=0.5)
    board.track("+3V3", (13, 21), (48, 21), (50, 19), width=0.4)
    board.track("+3V3", (50, 19), (52, 19))
    board.track("+3V3", (48, 21), (50, 23), (57.6, 23), (57.6, 26.73), width=0.4)
    board.track("+3V3", (28, 21), (28, 23.05))
    board.track("+3V3", (31, 21), (31, 25.6))
    board.track("/IO0", (18, 24.65), (28, 24.65))
    board.track("/IO1", (18, 27.19), (31, 27.19))
    board.track("/LED_A", (resistor[0] + step, resistor[1]), led)
    for start, end in [((4, 13.5), (4, 15)), ((8, 23), (6, 23)),
                       ((led[0] + step, led[1]), led_ground),
                       ((47, 22.6), (47, 23.7)), ((55.5, 24.6), (52.8, 24.6)),
                       ((4.5, 20.6), (4.5, 22)),
                       ((52, 20), (50.6, 20.4)), ((54, 30.54), (54, 32))]:
        board.track("GND", start, end)
        board.via("GND", end)

    board.part("J2", "USB", (4, 12), [
        (0, -1, 1.6, 0.5, "/VBUS"), (0, 0, 1.6, 0.3, "/USB_D+"), (0, 0.5, 1.6, 0.3, "/USB_D-"),
        (0, 1.5, 1.6, 0.6, "GND"),
    ], body=(-4, -2.4, -0.4, 2.9))
    left = {0: "/MCO_CLK", 1: "/LED_EN", 8: "/USB_D+", 9: "/USB_D-", 14: "+3V3", 16: "GND"}
    board.part("U1", "MCU", (54.5, 16), [
        *[(-2.5, -4 + 0.5 * i, 1.2, 0.28, left.get(i, "")) for i in range(17)],
        *[(2.5, 4 - 0.5 * i, 1.2, 0.28, "") for i in range(17)],
    ], CHIP, body=(-2.2, -4.4, 2.2, 4.4))
    board.part("U2", "Flash", (55.8, 28.635), [
        *[(-1.8, -1.905 + 1.27 * i, 1.4, 0.6, n)
          for i, n in enumerate(["", "/SPI_CLK", "", "GND"])],
        *[(1.8, 1.905 - 1.27 * i, 1.4, 0.6, n) for i, n in enumerate(["", "", "", "+3V3"])],
    ], CHIP, body=(-1.4, -2.45, 1.4, 2.45))
    board.part("U3", "3V3_Regulator", (10, 21), [
        (-2, -2, 1.8, 1, "/VBUS"), (-2, 0, 1.8, 1, "+3V3"), (-2, 2, 1.8, 1, "GND"),
        (3, 0, 1.8, 3.4, "+3V3"),
    ], REGULATOR, body=(-1.4, -3.2, 2.4, 3.2))
    board.track("+3V3", (8, 21), (13, 21), width=0.4)
    board.part("TP1", "Clock_out", (8, 5), [(0, 0, 1.5, 1.5, "/MCO_CLK")])
    board.part("J3", "SPI", (7, 31), [(0, 0, 1.6, 0.8, "/SPI_CLK")])
    two = (0, 0, 0.9, 0.9)
    for ref, value, at, shift, nets in [
        ("R1", "330R", resistor, (step, 0), ("/LED_EN", "/LED_A")),
        ("D1", "LED", led, (step, 0), ("/LED_A", "GND")),
        ("R2", "10k", (28, 23.05), (0, 1.6), ("+3V3", "/IO0")),
        ("R3", "10k", (31, 25.6), (0, 1.6), ("+3V3", "/IO1")),
        ("C1", "100n", (47, 21), (0, 1.6), ("+3V3", "GND")),
        ("C2", "100n", (55.5, 23), (0, 1.6), ("+3V3", "GND")),
        ("C3", "10u", (4.5, 19), (0, 1.6), ("/VBUS", "GND")),
    ]:
        board.part(ref, value, at, [(*two, nets[0]), (*shift, *two[2:], nets[1])],
                   body=between(*shift))

    pins = [(18, 24.65 + 2.54 * i) for i in range(5)]
    board.header("J1", pins[0], [f"/IO{i}" for i in range(5)])
    holes = [Point(p).buffer(0.85 + (0.2 if fixed else 0.5)) for p in pins]
    if not fixed:
        holes.append(LineString(slot).buffer(0.125 + 0.5))
        holes += [Point(p).buffer(0.4 + 0.5) for p in (slot[0], slot[-1])]
    board.zone("GND", "B.Cu", PLANE - unary_union(holes))
    board.save(name)


if __name__ == "__main__":
    make_all()
