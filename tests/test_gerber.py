"""The readers of single files: Gerber, drill, netlist, and which file is which layer.

The files here are written by hand, so every right answer can be worked out on paper. Numbers
have three digits before and three after the point: 1500 is 1.5 mm. Whole boards are in
test_fabrication.py.
"""

import math

import pytest

from pcbsense.parser import ipc356, layers
from pcbsense.parser.apertures import ApertureError, evaluate, macro, standard
from pcbsense.parser.drill import Reading, holes, looks_like_drill, parse_excellon, place
from pcbsense.parser.gerber import GerberError, looks_like_gerber, parse_gerber

HEAD = "%FSLAX33Y33*%%MOMM*%"


def draw(body: str, head: str = HEAD):
    return parse_gerber(f"{head}{body}M02*").objects


# --------------------------------------------------------------------------- numbers
@pytest.mark.parametrize(("head", "written", "mm"), [
    ("%FSLAX33Y33*%%MOMM*%", "X1500Y0", 1.5),
    ("%FSLAX46Y46*%%MOMM*%", "X-1500000Y0", -1.5),
    ("%FSLAX24Y24*%%MOIN*%", "X15000Y0", 38.1),  # 1.5 inch
    # The old form without the zeros at the end: 015 means 01.5000 inch.
    ("%FSTAX24Y24*%%MOIN*%", "X015Y0", 38.1),
    ("G71*%FSLAX33Y33*%", "X1500Y0", 1.5),  # unit as an old G code
])
def test_numbers(head, written, mm):
    [pad] = draw(f"%ADD10C,1*%D10*{written}D03*", head)
    assert pad.at == pytest.approx((mm, 0))


def test_y_is_turned_over_and_old_coordinates_are_kept():
    pads = draw("%ADD10C,1*%D10*X1000Y2000D03*X3000D03*Y500D03*")
    assert [p.at for p in pads] == [(1, -2), (3, -2), (3, -0.5)]


def test_steps_instead_of_places():
    pads = draw("%ADD10C,1*%D10*X1000Y1000D03*X500Y0D03*", "%FSLIX33Y33*%%MOMM*%")
    assert [p.at for p in pads] == [(1, -1), (1.5, -1)]


def test_a_line_without_repeating_d01():
    lines = draw("%ADD10C,0.2*%D10*X0Y0D02*X1000Y0D01*X2000Y0*")
    assert [(d.kind, d.at[0], d.end[0]) for d in lines] == [("draw", 0, 1), ("draw", 1, 2)]


# --------------------------------------------------------------------------- arcs
def test_quarter_circle():
    # From (10, 0) counter-clockwise to (0, 10) around (0, 0). Half way is at 45 degrees.
    [arc] = draw("%ADD10C,0.2*%D10*G75*X10000Y0D02*G03X0Y10000I-10000J0D01*")
    assert arc.mid == pytest.approx((10 / math.sqrt(2), -10 / math.sqrt(2)))


def test_the_same_arc_in_the_old_form_without_signs():
    [arc] = draw("%ADD10C,0.2*%D10*G74*X10000Y0D02*G03X0Y10000I10000J0D01*")
    assert arc.mid == pytest.approx((10 / math.sqrt(2), -10 / math.sqrt(2)))


def test_full_circle_as_an_area():
    [disc] = draw("G75*G36*X10000Y5000D02*G02X10000Y5000I-5000J0D01*G37*")
    assert disc.shape().area == pytest.approx(math.pi * 25, rel=0.01)
    assert disc.shape().centroid.coords[0] == pytest.approx((5, -5), abs=0.01)


# --------------------------------------------------------------------------- areas
def test_a_hole_made_with_a_cut():
    """A 10 mm square with a 2 mm hole. One line runs to the hole, around it, and back."""
    path = ("X0Y0D02*G01X10000D01*Y10000D01*X0D01*Y4000D01*X4000D01*Y6000D01*X6000D01*Y4000D01*"
            "X4000D01*X0D01*Y0D01*")
    [area] = draw(f"G36*{path}G37*")
    assert area.shape().area == pytest.approx(100 - 4)


def test_two_areas_between_g36_and_g37():
    square = "X{0}Y0D02*G01X{1}D01*Y1000D01*X{0}D01*Y0D01*"
    areas = draw(f"G36*{square.format(0, 1000)}{square.format(5000, 6000)}G37*")
    assert [a.shape().area for a in areas] == pytest.approx([1, 1])


# --------------------------------------------------------------------------- pens
@pytest.mark.parametrize(("letter", "numbers", "area"), [
    ("C", [2], math.pi),
    ("C", [2, 1], math.pi * 0.75),  # with a hole of 1 mm
    ("R", [2, 1], 2),
    ("R", [2, 1, 0.5, 0.5], 1.75),  # with a square hole, an old form
    ("O", [3, 1], 2 + math.pi / 4),  # 2 x 1 mm and two half circles
    ("P", [2, 4], 2),  # a square with corners on a circle of 2 mm
])
def test_standard_pens(letter, numbers, area):
    assert standard(letter, numbers).shape.area == pytest.approx(area, rel=0.005)


def test_sums_in_a_macro():
    assert evaluate("$1-2x($3+0.1)", {1: 5, 3: 0.4}) == pytest.approx(4)
    assert evaluate("-$1/4", {1: 2}) == -0.5
    assert evaluate("$9", {}) == 0  # the specification says so
    for wrong in ("1+", "(1", "1/0", "hello"):
        with pytest.raises(ApertureError):
            evaluate(wrong, {})


@pytest.mark.parametrize(("body", "given", "area"), [
    (["1,1,$1,0,0"], [2], math.pi),
    (["21,1,$1,$2,0,0,30"], [4, 1], 4),  # turned, but the area stays
    (["1,1,2,0,0", "21,0,1,1,0,0,0"], [], math.pi - 1),  # exposure 0 rubs out
    (["$2=$1x2", "21,1,$2,$2,0,0,0"], [1], 4),
    (["4,1,3,0,0,4,0,0,4,0,0,0"], [], 8),  # a triangle
    (["20,1,1,0,0,5,0,0"], [], 5),
    (["5,1,4,0,0,2,0"], [], 2),
    (["0 only a note", "21,1,1,1,0,0,0"], [], 1),
])
def test_macros(body, given, area):
    assert macro(body, given, 1).area == pytest.approx(area, rel=0.005)


def test_a_thermal_has_four_gaps():
    # Ring of 4 and 2 mm with gaps of 0.5 mm. Each gap takes about 1 x 0.5 mm.
    shape = macro(["7,0,0,4,2,0.5,0"], [], 1)
    assert len(shape.geoms) == 4
    assert shape.area == pytest.approx(3 * math.pi - 4 * 0.5, rel=0.02)


def test_a_macro_in_inches():
    [pad] = draw("%AMBOX*21,1,$1,$1,0,0,0*%%ADD10BOX,0.1*%D10*X0Y0D03*", "%FSLAX24Y24*%%MOIN*%")
    assert pad.shape().area == pytest.approx(2.54**2)


def test_a_macro_that_is_not_symmetric_is_turned_over_too():
    [pad] = draw("%AMUP*21,1,1,1,0,2,0*%%ADD10UP*%D10*X0Y0D03*")
    assert pad.shape().centroid.coords[0] == pytest.approx((0, -2))


# --------------------------------------------------------------------------- repeats
def test_step_and_repeat():
    pads = draw("%ADD10C,1*%D10*%SRX2Y3I10J20*%X1000Y1000D03*%SR*%X0Y0D03*")
    assert sorted(p.at for p in pads) == [
        (0, 0), (1, -41), (1, -21), (1, -1), (11, -41), (11, -21), (11, -1)
    ]


def test_a_block_is_a_stamp_and_can_be_turned():
    pads = draw("%ADD10C,1*%%ABD20*%D10*X2000Y0D03*%AB*%D20*X0Y0D03*%LR90*%X10000Y0D03*")
    assert [p.at for p in pads] == [pytest.approx((2, 0)), pytest.approx((10, -2))]


def test_a_block_that_rubs_out():
    """Stamped with clear polarity, everything in the block changes over (specification 4.11)."""
    block = "%ADD10C,1*%%ABD20*%D10*X0Y0D03*%LPC*%X2000Y0D03*%LPD*%%AB*%"
    pads = draw(block + "D20*X0Y0D03*%LPC*%X0Y5000D03*")
    assert [p.dark for p in pads] == [True, False, False, True]


def test_a_mirrored_and_scaled_pad():
    [pad] = draw("%AMR*21,1,1,1,2,0,0*%%ADD10R*%D10*%LMX*%%LS2*%X0Y0D03*")
    assert pad.shape().centroid.coords[0] == pytest.approx((-4, 0))
    assert pad.shape().area == pytest.approx(4)


def test_a_repeat_cannot_fill_the_memory(monkeypatch):
    monkeypatch.setattr("pcbsense.parser.gerber.MOST_OBJECTS", 10_000)
    with pytest.raises(GerberError, match="too many"):
        nested = "".join(f"%ABD{n + 1}*%D{n}*" + "X0Y0D03*" * 40 + "%AB*%" for n in range(20, 25))
        draw(f"%ADD20C,1*%{nested}D25*X0Y0D03*")


# --------------------------------------------------------------------------- facts of X2
def test_names_and_pins():
    image = parse_gerber(
        HEAD + "%TF.FileFunction,Copper,L1,Top*%%TA.AperFunction,SMDPad,CuDef*%%ADD10C,1*%%TD*%"
        "D10*%TO.N,USB_D+*%%TO.P,U1,7,D\\u002B*%X0Y0D03*%TD.P*%%TO.N,N/C*%X1Y0D03*%TD*%X2Y0D03*M02*"
    )
    assert image.attributes[".FileFunction"] == ("Copper", "L1", "Top")
    first, second, third = image.objects
    assert (first.net, first.pin, first.role) == ("USB_D+", ("U1", "7", "D+"), "SMDPad")
    assert (second.net, second.pin) == ("", None)  # the file says: this has no net
    assert third.net is None  # the file says nothing


def test_facts_hidden_in_comments():
    [pad] = draw("%ADD10C,1*%G04 #@! TO.N,GND*D10*X0Y0D03*")
    assert pad.net == "GND"


def test_eagle_writes_a_percent_sign_in_a_comment():
    [pad] = draw("G04 100% done*%ADD10C,1*%D10*X0Y0D03*")
    assert pad.at == (0, 0)


# --------------------------------------------------------------------------- mistakes
@pytest.mark.parametrize(("text", "message"), [
    (HEAD + "D10*X0Y0D03*", "never says what that is"),
    ("%ADD10C,1*%D10*X0Y0D03*", "how its numbers are written"),
    (HEAD + "X0Y0D02*X1Y0D01*", "before it chooses a pen"),
    (HEAD + "%ADD10NEW,1*%", "no macro called"),
    (HEAD + "%ADD10C*%", "wrong numbers"),
    (HEAD + "%SFA2B2*%", "old order"),
])
def test_what_cannot_be_read_is_an_error(text, message):
    with pytest.raises(GerberError, match=message):
        parse_gerber(text)


# --------------------------------------------------------------------------- drill files
def drilled(text: str) -> list[tuple]:
    raw = parse_excellon(text)
    return [(round(h.at[0], 3), round(h.at[1], 3), round(h.drill, 3)) for h in
            holes(raw, raw.said)]


def test_holes_with_a_decimal_point():
    text = "M48\nMETRIC\nT1C0.3\nT2C1.0\n%\nT1\nX1.5Y2.0\nX3.0\nT2\nX-4.25Y0\nM30\n"
    assert looks_like_drill(text)
    assert drilled(text) == [(1.5, -2, 0.3), (3, -2, 0.3), (-4.25, 0, 1)]


def test_holes_in_inches_without_a_point():
    # LZ: the zeros in front are written, those at the end are not. 015 means 01.5 inch.
    assert drilled("M48\nINCH,LZ\nT1C0.04\n%\nT1\nX015Y0\nM30\n") == [(38.1, 0, 1.016)]
    assert drilled("M48\nINCH,TZ\nT1C0.04\n%\nT1\nX15000Y0\nM30\n") == [(38.1, 0, 1.016)]


def test_slots():
    drill = "M48\nMETRIC\nT1C0.5\n%\nT1\n"
    for path in ("X1.0Y1.0G85X4.0Y1.0\n", "G00X1.0Y1.0\nM15\nG01X4.0Y1.0\nM16\n"):
        raw = parse_excellon(drill + path)
        [slot] = holes(raw, raw.said)
        assert (slot.at, slot.end) == ((1, -1), (4, -1))


def test_the_same_hole_repeated():
    assert drilled("M48\nMETRIC\nT1C0.5\n%\nT1\nX1.0Y1.0\nR3X2.0\n") == [
        (x, -1, 0.5) for x in (1, 3, 5, 7)
    ]


def test_plated_or_not():
    raw = parse_excellon("M48\nMETRIC\n;TYPE=PLATED\nT1C0.3\n;TYPE=NON_PLATED\nT2C3.0\n%\n"
                         "T1\nX1.0Y1.0\nT2\nX2.0Y2.0\n")
    assert [h.plated for h in holes(raw, raw.said)] == [True, False]


def test_a_wrong_number_format_is_put_right_by_the_pads():
    """The file says nothing about its digits. Pads are at 10, 20 and 30 mm, written as 1000."""
    pads = {(10, -10), (20, -10), (30, -15)}
    raw = parse_excellon("M48\nMETRIC\nT1C0.5\n%\nT1\nX1000Y1000\nX2000Y1000\nX3000Y1500\n")
    assert raw.said == Reading(1.0, 3, 3, False)  # the usual reading would give 1, 2 and 3 mm

    def on_pads(found):
        return sum((round(h.at[0], 3), round(h.at[1], 3)) in pads for h in found) / len(found)

    found, fits = place(raw, on_pads)
    assert fits
    assert {(round(h.at[0], 3), round(h.at[1], 3)) for h in found} == pads
    assert place(raw, lambda _: 0.0)[1] is False  # nothing fits: say so, do not guess


# --------------------------------------------------------------------------- netlist
def test_netlist():
    text = (
        "P  UNITS CUST 0\nP  NNAME1 A_NET_NAME_THAT_IS_LONG\n"
        "327+3V3             U1    -15         A01X+020472Y-007480X0472Y0110R000 S2      \n"
        "317NNAME1           VIA        MD0157PA00X+010000Y+010000X0315Y0000R000 S3      \n"
        "327N/C              J1    -2          A02X+000000Y+000000X0100Y0100R090 S1      \n"
        "999\n"
    )
    assert ipc356.looks_like_netlist(text)
    pin, via, free = ipc356.parse_ipc356(text)
    assert (pin.net, pin.part, pin.pin, pin.side) == ("+3V3", "U1", "15", 1)
    assert pin.at == pytest.approx((52.0, 19.0), abs=0.002)  # 2.0472 and 0.7480 inch
    assert (via.net, via.part, via.side) == ("A_NET_NAME_THAT_IS_LONG", "", 0)
    assert via.at == pytest.approx((25.4, -25.4))
    assert (free.net, free.side, free.turn) == ("", 2, 90)


def test_netlist_in_millimetres():
    [pin] = ipc356.parse_ipc356(
        "P  UNITS CUST 1\n"
        "327GND              U1    -1          A01X+012500Y-003000X0500Y0500R000 S2      \n"
    )
    assert pin.at == pytest.approx((12.5, 3))


# --------------------------------------------------------------------------- which layer is it
def order(*names: str, **chosen: str) -> dict[str, str]:
    return layers.arrange({n: layers.from_name(n) for n in names}, chosen)


@pytest.mark.parametrize("names", [
    ["b.gtl", "b.g1", "b.g2", "b.gbl"],  # Protel, Altium, JLCPCB
    ["b-F_Cu.gbr", "b-In1_Cu.gbr", "b-In2_Cu.gbr", "b-B_Cu.gbr"],  # KiCad
    ["top.art", "layer2.art", "layer3.art", "bottom.art"],  # OrCAD, Allegro
    ["Copper_Top.gbr", "Copper_Inner_L2.gbr", "Copper_Inner_L3.gbr", "Copper_Bottom.gbr"],
    ["Conductive-1.gbr", "Conductive-2.gbr", "Conductive-3.gbr", "Conductive-4.gbr"],  # Zuken
])
def test_usual_names(names):
    mixed = [names[2], names[0], names[3], names[1]]  # the order in the folder does not matter
    assert order(*mixed) == dict(zip(names, ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], strict=True))


@pytest.mark.parametrize(("name", "kind"), [
    ("b.gts", "skip"), ("b.gto", "skip"), ("b.gtp", "skip"), ("b.gko", "outline"),
    ("b-Edge_Cuts.gbr", "outline"), ("BoardOutline.ger", "outline"), ("b.cmp", "top"),
    ("b.sol", "bottom"), ("SolderMaskTop.gbr", "skip"), ("silkscreen_bottom.gbr", "skip"),
])
def test_other_files(name, kind):
    assert layers.from_name(name).kind == kind


@pytest.mark.parametrize("names", [
    ["top.art", "gnd2.art", "layer3.art", "bottom.art"],  # two ways of counting
    ["a.gtl", "b.gtl", "a.gbl"],  # two boards in one folder
    ["b.gtl", "b.g1"],  # the bottom is missing
])
def test_when_the_order_is_not_clear_it_asks(names):
    with pytest.raises(layers.LayersUnclear) as problem:
        order(*names)
    assert [name for name, _ in problem.value.files] == names


def test_what_the_user_says_wins():
    names = ["top.art", "gnd2.art", "layer3.art", "bottom.art"]
    said = {"gnd2.art": "In2.Cu", "layer3.art": "In1.Cu"}
    assert order(*names, **said) == {
        "top.art": "F.Cu", "layer3.art": "In1.Cu", "gnd2.art": "In2.Cu", "bottom.art": "B.Cu"
    }


def test_x2_wins_over_the_name():
    text = "%TF.FileFunction,Copper,L2,Inr*%%FSLAX33Y33*%"
    assert layers.identify("b.gtl", text, {}, {}).kind == "inner"
    assert looks_like_gerber(text)
