import pytest

from pcbsense.parser import BoardError, load_board

HEAD = '(kicad_pcb (version {v}) (generator "pcbnew") (general (thickness 1.6))'
LAYERS = '(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal))'


@pytest.fixture
def load(tmp_path):
    def run(body: str, version: int = 20241229, layers: str = LAYERS):
        path = tmp_path / "t.kicad_pcb"
        path.write_text(f"{HEAD.format(v=version)} {layers} {body})", encoding="utf-8")
        return load_board(path)

    return run


def test_both_net_styles_give_the_same_board(board_path):
    new = load_board(board_path("slot_under_track"))
    old = load_board(board_path("slot_under_track_kicad9"))
    assert new.tracks == old.tracks
    assert new.zones == old.zones
    assert new.nets == old.nets == ["/USB_D+", "GND"]


def test_layers_are_sorted_top_to_bottom(load):
    assert load("").copper_layers == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def test_net_number_that_does_not_exist(load):
    board = load('(segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net 7))')
    assert board.tracks[0].net == ""


def test_pad_position_follows_the_footprint_rotation(load):
    board = load(
        '(footprint "R" (layer "F.Cu") (at 100 50 90) (property "Reference" "R1")'
        ' (pad "1" smd rect (at 2 0 90) (size 1 0.5) (layers "F.Cu" "F.Mask") (net 1 "A")))'
    )
    pad = board.pads[0]
    # +2 mm along X, turned 90 degrees counter-clockwise on screen, is 2 mm up: -2 in Y.
    assert pad.at == pytest.approx((100, 48))
    assert (pad.net, pad.footprint, pad.layers) == ("A", "R1", ("F.Cu",))


def test_layer_wildcards_and_via_span(load):
    board = load(
        '(footprint "J" (layer "F.Cu") (at 0 0)'
        ' (pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu" "*.Mask")))'
        '(via (at 1 1) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 0))'
        '(via blind (at 1 1) (size 0.8) (drill 0.4) (layers "F.Cu" "In1.Cu") (net 0))'
    )
    assert board.pads[0].layers == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert board.vias[0].layers == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert board.vias[1].layers == ("F.Cu", "In1.Cu")


def test_rule_areas_are_not_copper(load):
    board = load(
        '(zone (net 0) (net_name "") (layer "F.Cu") (keepout (tracks not_allowed))'
        " (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))"
    )
    assert board.zones == []


def test_zone_on_several_layers(load):
    ring = "(pts (xy 0 0) (xy 9 0) (xy 9 9))"
    board = load(
        f'(net 1 "GND") (zone (net 1) (net_name "GND") (layers "F&B.Cu") (fill yes)'
        f' (polygon {ring}) (filled_polygon (layer "F.Cu") {ring})'
        f' (filled_polygon (layer "B.Cu") {ring}))'
    )
    zone = board.zones[0]
    assert zone.layers == ("F.Cu", "B.Cu")
    assert [(f.net, f.layer) for f in zone.fills] == [("GND", "F.Cu"), ("GND", "B.Cu")]


def test_newer_format_gives_a_warning(load):
    assert "newer" in load("", version=20990101).warnings[0]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("(kicad_sch (version 20241229))", "not a KiCad board"),
        ("(kicad_pcb (version 20171130) (layers))", "older than 6"),
        ("(kicad_pcb (version 20241229)", "never close"),
        ("PK\x03\x04", "not a readable KiCad board"),
        ('(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal)) (segment (start x y)))',
         "does not understand"),
    ],
)
def test_bad_files_give_a_clear_message(tmp_path, text, message):
    path = tmp_path / "bad.kicad_pcb"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(BoardError, match=message):
        load_board(path)


def test_missing_file(tmp_path):
    with pytest.raises(BoardError, match="not found"):
        load_board(tmp_path / "nothing.kicad_pcb")
