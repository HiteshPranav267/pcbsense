"""The power check on small boards. Every expected number is worked out by hand.

J1 feeds U1 over 40 mm. Their pads are 1 mm wide, so 39 mm of track is a resistor.
Copper is 35 µm thick, and a square of it has 1.72e-8 / 0.000035 = 0.4914 mohm.
"""

import itertools
from pathlib import Path

import pytest
import shapely
from shapely import affinity

from pcbsense.checks import run_checks
from pcbsense.config import Config, PowerConfig, RailConfig
from pcbsense.copper import Copper
from pcbsense.model import Board, CheckStatus, CopperPolygon, Footprint, Pad
from pcbsense.network import NetCopper
from pcbsense.parser import load_board

SQUARE = 0.0004914


def rules(result):
    return [finding.rule_id for finding in result.findings]


def drop(result, part="U1"):
    return next(load.drop_low for load in result.loads if load.part == part)


def test_nothing_is_guessed_without_currents(board_path):
    result = run_checks(load_board(board_path("rail_track")), Config())[1]
    assert result.status is CheckStatus.NOT_CHECKED
    assert not result.findings


def test_one_track(check_power):
    # 39 mm / 0.25 mm = 156 squares, 76.7 mohm. At 0.8 A that is 61.3 mV.
    result = check_power("rail_track", {"U1": 0.8})
    assert drop(result) == pytest.approx(0.8 * 156 * SQUARE, rel=0.002)
    # 0.8 A needs (0.8 / 0.1322)^1.3793 = 11.98 mil², which is 0.221 mm. 0.25 mm is enough,
    # and 61.3 mV is 1.2 % of 5 V.
    assert result.status is CheckStatus.CHECKED
    assert rules(result) == []


def test_a_track_that_gets_warm(check_power):
    # 1.5 A needs (1.5 / 0.1322)^1.3793 = 28.5 mil², which is 0.526 mm. The rise is
    # (1.5 / (0.048 * 13.56^0.725))^(2.2727) = 34 °C, so it is worth fixing.
    result = check_power("rail_track", {"U1": 1.5}, max_drop_percent=100)
    [finding] = result.findings
    assert (finding.rule_id, finding.severity, finding.layer) == ("PWR-WIDTH", "medium", "F.Cu")
    assert finding.confidence == "medium"  # the file does not say how thick the copper is
    assert (finding.x, finding.y) == (30, 20)
    assert "0.55 mm" in finding.limit
    assert "about 35 °C" in finding.what


def test_severity_follows_the_temperature(check_power):
    # The rise grows with the current to the power 2.27. At 1 A it is 13.5 °C, at 2 A 65 °C.
    assert check_power("rail_track", {"U1": 1}).findings[0].severity == "low"
    assert check_power("rail_track", {"U1": 2}).findings[0].severity == "high"


def test_two_tracks_share_the_current(check_power):
    # Each one carries 0.8 A, which 0.25 mm can take. One track alone could not carry 1.6 A.
    result = check_power("rail_two_tracks", {"U1": 1.6})
    assert drop(result) == pytest.approx(0.8 * 156 * SQUARE, rel=0.002)
    assert rules(result) == []


def test_a_branch_only_carries_its_own_current(check_power):
    # 2 A goes to U1 over 1 mm (needs 0.79 mm). U2 takes 0.1 A over a 0.15 mm branch.
    result = check_power("rail_branch", {"U1": 2, "U2": 0.1})
    assert rules(result) == []
    # Trunk to the middle: 19.5 mm at 2.1 A, 1 mm wide. The branch joins the trunk's centre
    # line, so its resistor is 9.5 mm long: 63.33 squares at 0.1 A.
    assert drop(result, "U2") == pytest.approx(
        (19.5 * 2.1 + 9.5 / 0.15 * 0.1) * SQUARE, rel=0.002
    )
    assert drop(result, "U1") == pytest.approx((19.5 * 2.1 + 19.5 * 2) * SQUARE, rel=0.002)


def test_a_via_adds_its_own_resistance(check_power):
    # Top: 20 mm less 0.5 mm pad and 0.4 mm via = 19.1. Bottom: less 0.4 and the 0.85 mm pin
    # of U3 = 18.75. The via has 0.824 mohm (see test_physics_power).
    result = check_power("rail_via", {"U1": 1})
    assert drop(result) == pytest.approx((19.1 + 18.75) * SQUARE + 0.000824, rel=0.002)


def test_a_short_neck_is_cooled_by_the_copper_around_it(check_power):
    assert rules(check_power("rail_neck", {"U1": 1.5})) == []
    assert rules(check_power("rail_neck", {"U1": 1.5}, short_neck_mm=1)) == ["PWR-WIDTH"]
    # At 3 A the formula gives over 100 °C. That is not harmless, however short it is.
    assert rules(check_power("rail_neck", {"U1": 3})) == ["PWR-WIDTH"]


def test_an_inner_track_needs_more_copper(check_power):
    # 1 A, inner: (1 / 0.0661)^1.3793 = 42.4 mil², which is 0.78 mm. Outer it is 0.3 mm.
    [finding] = check_power("rail_inner", {"U1": 1}).findings
    assert (finding.rule_id, finding.layer) == ("PWR-WIDTH", "In1.Cu")
    assert "0.8 mm" in finding.limit


def test_a_zone_is_a_sheet_of_copper(check_power):
    # 39 mm between the pads, 10 mm wide: 3.9 squares.
    result = check_power("rail_zone", {"U1": 10})
    assert drop(result) == pytest.approx(10 * 3.9 * SQUARE, rel=0.03)
    assert rules(result) == []


def test_a_neck_in_a_zone(check_power):
    # The neck alone is 1 square, and 37 mm of the full strip is 3.7. The current also has to
    # squeeze together on both sides, so the answer lies above 4.7 squares. A strip that
    # narrows from 10 to 2 mm adds under one square on each side.
    squares = drop(check_power("rail_zone_neck", {"U1": 1})) / SQUARE
    assert 4.7 < squares < 6.7


def test_voltage_lost_on_the_way(check_power):
    # 4 A over 76.7 mohm is 307 mV, twice the limit of 150 mV (3 % of 5 V).
    result = check_power("rail_track", {"U1": 4}, max_rise_c=99, high_rise_c=100)
    finding = next(f for f in result.findings if f.rule_id == "PWR-DROP")
    assert finding.severity == "high"
    assert finding.measured.startswith("310 to 440 mV lost")
    assert (finding.x, finding.y) == (30, 20)


def test_a_drop_near_the_limit_is_only_a_hint(check_power):
    # 1.5 A: 115 mV on a cold board and 166 mV on a warm, thin one. The limit is 150 mV.
    result = check_power("rail_track", {"U1": 1.5}, max_rise_c=99)
    [finding] = result.findings
    assert (finding.rule_id, finding.severity, finding.confidence) == ("PWR-DROP", "low", "low")
    assert "may lose" in finding.title


def test_the_suggested_width_is_enough(board_path, check_power):
    from dataclasses import replace

    result = check_power("rail_track", {"U1": 3}, max_rise_c=99, high_rise_c=100)
    finding = next(f for f in result.findings if f.rule_id == "PWR-DROP")
    width = float(finding.fix.split("part about ")[1].split(" mm")[0])
    board = load_board(board_path("rail_track"))
    board.tracks = [replace(track, width=width) for track in board.tracks]
    rail = RailConfig("J1", {"U1": 3})
    config = Config(power=PowerConfig(max_rise_c=99, high_rise_c=100, rails={"+5V": rail}))
    assert rules(run_checks(board, config)[1]) == []


@pytest.mark.parametrize(("board", "loads", "source", "words"), [
    ("rail_unfilled", {"U1": 1}, "J1", "not filled"),
    ("rail_broken", {"U1": 1}, "J1", "joined by copper"),
    ("rail_track", {"U9": 1}, "J1", "No pin of U9"),
    ("rail_track", {"U1": 1}, "J9", "No pin of J9"),
])
def test_missing_data_is_not_a_pass(check_power, board, loads, source, words):
    result = check_power(board, loads, source)
    assert result.status is CheckStatus.NOT_CHECKED
    assert words in " ".join(result.notes)
    assert not result.findings


def test_unknown_voltage_is_said(board_path):
    board = load_board(board_path("demo"))
    config = Config(power=PowerConfig(rails={"/VBUS": RailConfig("J2", {"U3": 0.5})}))
    result = run_checks(board, config)[1]
    assert result.status is CheckStatus.PARTIAL
    assert "volts = 5" in result.notes[0]
    config.power.rails["/VBUS"].volts = 5
    assert run_checks(board, config)[1].status is CheckStatus.CHECKED


def test_practice_board(board_path):
    rails = {"+5V": RailConfig("J1", {"J2": 2, "U1": 0.5}), "+3V3": RailConfig("U1", {"U2": 0.5})}
    ground, power, _ = run_checks(
        load_board(board_path("demo-power")), Config(power=PowerConfig(rails=rails))
    )
    assert ground.status is CheckStatus.CHECKED
    assert not ground.findings
    assert sorted((f.rule_id, f.net, f.severity) for f in power.findings) == [
        ("PWR-DROP", "+3V3", "medium"), ("PWR-DROP", "+5V", "medium"), ("PWR-WIDTH", "+5V", "high"),
    ]
    lost = {load.part: load.drop_low for load in power.loads}
    # +5V to J2: 4.47 + 40 + 4.47 mm, less the round pads (0.85 mm at each end), is 47.2 mm of
    # 0.3 mm track, or 157.5 squares. At 2 A that is 155 mV, just above 3 % of 5 V.
    assert lost["J2"] == pytest.approx(2 * 157.5 * SQUARE, rel=0.005)
    # +3V3 to U2: 7 + 44 + 15 + 2.6 mm, less 0.6 mm in each pad, is 67.4 mm of 0.15 mm track.
    # The pad of C2 lies on it and takes 0.9 mm of that: 66.5 mm.
    assert lost["U2"] == pytest.approx(0.5 * 66.5 / 0.15 * SQUARE, rel=0.005)


def _touching(board, net):
    """The pins of a net, grouped by merging copper shapes. A second way to the same answer."""
    copper = Copper(board)
    islands = []
    for layer in board.copper_layers:
        shape = copper.fills(layer, lambda n: n == net).union(
            copper.routed(layer, lambda n: n == net)
        )
        islands += [(layer, part) for part in shapely.get_parts(shape) if not part.is_empty]
    groups = [{i} for i in range(len(islands))]
    links = [(v.at, v.layers) for v in board.vias if v.net == net]
    links += [(p.at, p.layers) for p in board.pads if p.net == net]
    for at, layers in links:
        near = {i for i, (layer, part) in enumerate(islands)
                if layer in layers and part.distance(shapely.Point(at)) < 0.01}
        joined = [g for g in groups if g & near]
        groups = [g for g in groups if not g & near] + [set().union(*joined)]
    return {
        frozenset((p.footprint, p.number) for p in board.pads if p.net == net and any(
            islands[i][0] in p.layers and islands[i][1].distance(shapely.Point(p.at)) < 0.01
            for i in group))
        for group in groups
    } - {frozenset()}


@pytest.mark.parametrize("name", ["demo", "demo-fixed", "demo-power", "rail_overlap", "rail_via"])
def test_joined_pins_agree_with_merged_shapes(board_path, name):
    board = load_board(board_path(name))
    for net in {pad.net for pad in board.pads if pad.net}:
        copper = NetCopper(board, net, lambda layer: 0.035)
        for group in _touching(board, net):
            solution = copper.solve([copper._find(copper._pads[0][1])], [])
            reached = {(p.footprint, p.number) for p, node in copper._pads
                       if solution.reached[copper._find(node)]}
            assert group <= reached or not group & reached


def test_copper_that_overlaps_at_the_edge_is_joined(check_power):
    assert check_power("rail_overlap", {"U1": 0.1}).status is CheckStatus.CHECKED


@pytest.mark.parametrize("angle", [0, 20, 45, 70])
@pytest.mark.parametrize("width", [1.0, 4.0])
def test_a_slanted_strip_of_zone_copper(angle, width):
    """Square cells fit a slanted strip worst. The answer is known: length over width."""
    strip = shapely.box(0, -width / 2, 40, width / 2)
    ends = [shapely.box(-3, -5, 0, 5), shapely.box(40, -5, 43, 5)]
    pads = [Pad("1", "P", tuple(affinity.rotate(shapely.Point(x, 0), angle, (0, 0)).coords[0]),
                (3, 10), "rect", -angle, ("F.Cu",), footprint=ref)
            for ref, x in (("A", -1.5), ("B", 41.5))]
    copper = affinity.rotate(shapely.union_all([strip, *ends]), angle, (0, 0))
    board = Board(
        Path("x"), 0, "", 1.6, ["F.Cu"], ["P"],
        footprints=[Footprint(p.footprint, "", "", (0, 0), 0, "F.Cu", (p,)) for p in pads],
        copper_shapes=[CopperPolygon("P", "F.Cu", tuple(copper.exterior.coords[:-1]))],
    )
    net = NetCopper(board, "P", lambda layer: 0.035)
    [end] = net.pads_of("B")
    squares = net.solve(net.pads_of("A"), [(end, 1.0)]).volts[end] / SQUARE
    assert squares == pytest.approx(40 / width, rel=0.01)


@pytest.mark.parametrize("name", ["demo", "demo-fixed", "demo-power"])
def test_practice_boards_have_no_shorts(board_path, name):
    board = load_board(board_path(name))
    copper = Copper(board)
    nets = sorted({t.net for t in board.tracks} | {p.net for p in board.pads})
    close = []
    for layer in board.copper_layers:
        shapes = {net: copper.routed(layer, lambda n, net=net: n == net) for net in nets}
        close += [
            (layer, one, two, round(shapes[one].distance(shapes[two]), 3))
            for one, two in itertools.combinations(nets, 2)
            if not shapes[one].is_empty and not shapes[two].is_empty
            and shapes[one].distance(shapes[two]) < 0.14
        ]
    assert close == []
