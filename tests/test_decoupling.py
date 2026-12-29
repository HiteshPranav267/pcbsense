"""Capacitors at supply pins, on small boards with lengths worked out by hand.

U1's supply pin is at (20, 20). Pads are 1 x 1 mm, so 0.5 mm of track at each end lies inside a
pad and does not count.
"""

import re

import pytest

from pcbsense.checks import run_checks
from pcbsense.checks.decoupling import capacitance_nf
from pcbsense.config import Config, DecouplingConfig
from pcbsense.model import CheckStatus
from pcbsense.parser import load_board
from pcbsense.physics.inductance import track_inductance_nh_per_mm, voltage_dip_v


@pytest.fixture
def check_caps(board_path):
    def run(name: str, **settings):
        config = Config(decoupling=DecouplingConfig(**settings))
        return run_checks(load_board(board_path(name)), config)[2]

    return run


def track_mm(finding) -> float:
    return float(re.match(r"([\d.]+) mm of track", finding.measured).group(1))


def test_close_enough(check_caps):
    result = check_caps("cap_near")  # 4 mm less 1 mm in the pads
    assert result.status is CheckStatus.CHECKED
    assert result.findings == []


def test_the_limit_is_the_length_of_the_track(check_caps):
    assert check_caps("cap_near", max_track_mm=3.01).findings == []
    [finding] = check_caps("cap_near", max_track_mm=2.99).findings
    assert track_mm(finding) == pytest.approx(3.0)


def test_too_far(check_caps):
    [finding] = check_caps("cap_far").findings  # 20 mm less 1 mm
    assert (finding.rule_id, finding.severity, finding.confidence) == ("CAP-FAR", "medium", "high")
    assert track_mm(finding) == pytest.approx(19.0)
    assert (finding.x, finding.y) == (20, 20)


def test_what_counts_is_the_copper_and_not_the_air(check_caps):
    # 2 mm apart, but the track is 9.5 + 2 + 9.5 = 21 mm long.
    [finding] = check_caps("cap_detour").findings
    assert track_mm(finding) == pytest.approx(21.0)


def test_through_the_board(check_caps):
    # Top: 4 mm less 0.5 mm of pad and 0.4 mm of via = 3.1. Board: 1.6. Bottom: 2 mm less 0.4
    # and 0.5 = 1.1. Together 5.8 mm.
    assert check_caps("cap_below").findings == []
    [finding] = check_caps("cap_below", max_track_mm=5).findings
    assert track_mm(finding) == pytest.approx(5.8)


def test_a_copper_area_counts_a_tenth(check_caps):
    # 30 mm from pad to pad, all of it in the area: counts as 3 mm.
    assert check_caps("cap_zone").findings == []
    assert check_caps("cap_zone", max_track_mm=3.01).findings == []
    [finding] = check_caps("cap_zone", max_track_mm=2.99).findings
    assert finding.measured.startswith("30 mm through a copper area")
    assert finding.confidence == "medium"


def test_only_an_electrolytic(check_caps):
    [finding] = check_caps("cap_only_large").findings
    assert (finding.rule_id, finding.severity) == ("CAP-NONE", "medium")
    assert "C1 (47uF)" in finding.measured


def test_a_part_that_is_not_fitted_does_not_help(check_caps):
    [finding] = check_caps("cap_not_fitted").findings
    assert (finding.rule_id, finding.severity) == ("CAP-NONE", "high")


def test_every_supply_pin_counts_but_a_chip_is_one_finding(check_caps):
    # U2's second pin at (40, 30): 18 mm to C2, less 1 mm.
    [finding] = check_caps("cap_two_pins").findings
    assert "U2" in finding.title
    assert "pin 2" in finding.measured
    assert track_mm(finding) == pytest.approx(17.0)


def test_names_alone_give_less_confidence(check_caps):
    [finding] = check_caps("cap_names_only").findings
    assert (finding.rule_id, finding.confidence) == ("CAP-NONE", "medium")


def test_the_chips_own_ground_counts(check_caps):
    assert check_caps("cap_own_ground").findings == []


def test_a_negative_supply_needs_one_too(check_caps):
    [finding] = check_caps("cap_negative").findings
    assert (finding.rule_id, finding.net) == ("CAP-NONE", "-12V")


@pytest.mark.parametrize(("name", "words"), [
    ("cap_zero_ohm", "through R1"), ("cap_not_joined", "copper does not join"),
])
def test_what_cannot_be_judged_is_said(check_caps, name, words):
    result = check_caps(name)
    assert result.findings == []
    assert result.status is CheckStatus.PARTIAL
    assert words in result.notes[0]


def test_no_pin_kinds_is_not_a_pass(check_caps):
    result = check_caps("solid_plane")
    assert result.status is CheckStatus.NOT_CHECKED


def test_a_part_can_be_left_out(check_caps):
    assert check_caps("cap_far", ignore=["u1"]).findings == []


def test_practice_boards(check_caps):
    for name in ("demo", "demo-fixed"):
        result = check_caps(name)
        assert (result.status, result.findings) == (CheckStatus.CHECKED, []), name
    # U2 to C2: along the track of 67.4 mm (see test_power), but C2's pad starts 2.55 mm after
    # U1's pin at (12, 28), which has 0.6 mm in its pad. The far edge of C2 is at y = 31.45.
    # From there: 3.55 + 44 + 15 + 2.6 mm, less 0.6 mm in U2's pad.
    [finding] = check_caps("demo-power").findings
    assert "U2" in finding.title
    assert track_mm(finding) == pytest.approx(64.55, abs=0.06)


@pytest.mark.parametrize(("value", "nf"), [
    ("100n", 100), ("100nF", 100), ("0.1uF", 100), ("0,1 uF", 100), ("4u7", 4700), ("2n2", 2.2),
    ("22pF_NM", 0.022), ("C_100n_0402", 100), ("CC1206_100NF_50V_10%_X7R", 100),
    ("CTEB_2.2UF_35V_10%_254-500X840", 2200), ("0.1uF/50V", 100), ("10u 6.3V", 10000),
    ("100µF", 100000), ("", None), ("0", None), ("DNP", None), ("C_Small", None),
])
def test_reading_values(value, nf):
    assert capacitance_nf(value) == (None if nf is None else pytest.approx(nf))


def test_track_inductance():
    # By hand, w = 0.25 and h = 1.6 mm: 8h/w = 51.2, w/4h = 0.039, ln(51.239) = 3.9365.
    # Times 0.2 is 0.7873 nH per mm. With h = 0.1: ln(3.2 + 0.625) = 1.3416, so 0.2683.
    assert track_inductance_nh_per_mm(0.25, 1.6) == pytest.approx(0.7873, abs=1e-4)
    assert track_inductance_nh_per_mm(0.25, 0.1) == pytest.approx(0.2683, abs=1e-4)


def test_voltage_dip():
    # By hand: 12 nH * 0.1 A / 2 ns = 0.6 V
    assert voltage_dip_v(12, 0.1, 2) == pytest.approx(0.6)


@pytest.mark.parametrize("call", [
    lambda: track_inductance_nh_per_mm(0, 1), lambda: track_inductance_nh_per_mm(1, 0),
    lambda: voltage_dip_v(-1, 1, 1), lambda: voltage_dip_v(1, 1, 0),
])
def test_impossible_values_are_errors(call):
    with pytest.raises(ValueError):
        call()


def test_what_the_parser_reads(board_path):
    board = load_board(board_path("cap_not_fitted"))
    fitted = {part.ref: part.fitted for part in board.footprints}
    assert fitted == {"U1": True, "C1": False}
    supply = next(pad for pad in board.pads if pad.footprint == "U1" and pad.net == "+3V3")
    assert (supply.kind, supply.function) == ("power_in", "VDD")


def test_the_words(check_caps):
    [finding] = check_caps("cap_far").findings
    # 19 mm of 0.25 mm track: 0.2683 and 0.7873 nH per mm give 5.1 and 15.0 nH. At 0.1 A in 2 ns
    # that is 0.25 and 0.75 V.
    assert "5 to 15 nH" in finding.what
    assert "0.3 to 0.7 V" in finding.what
    assert "pin 1 (VDD)" in finding.what
    assert "Check that nothing else is in the way" in finding.fix
