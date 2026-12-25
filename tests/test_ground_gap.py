"""Each board in tests/boards has one track along y = 20. See make_boards.py."""

import pytest
from shapely.geometry import LineString, box

from pcbsense.checks.ground_gap import detour_around
from pcbsense.config import Config, GroundGapConfig, NetConfig, RulesConfig
from pcbsense.model import CheckStatus, Confidence, Severity


def only(result):
    assert len(result.findings) == 1, [f.title for f in result.findings]
    return result.findings[0]


# --- boards that must stay quiet ---

@pytest.mark.parametrize(
    "name", ["solid_plane", "slot_beside_track", "via_clearance_only", "demo-fixed"]
)
def test_good_boards_have_no_findings(check, name):
    result = check(name)
    assert result.status is CheckStatus.CHECKED
    assert result.findings == []
    assert result.checked_nets  # it did look at the tracks


# --- boards with one known mistake ---

@pytest.mark.parametrize("name", ["slot_under_track", "slot_under_track_kicad9"])
def test_slot_under_track(check, name):
    finding = only(check(name))
    assert finding.rule_id == "GND-GAP"
    assert (finding.x, finding.y, finding.layer) == (30, 20, "F.Cu")
    # The slot is 1 mm wide and its nearer end is 8 mm away: 2 x 8 = 16 mm.
    assert finding.measured.startswith("1.0 mm of track")
    assert "roughly 16 mm" in finding.measured
    assert finding.severity is Severity.HIGH
    assert finding.confidence is Confidence.MEDIUM  # only the net name says it is fast


def test_header_row_with_joined_clearances(check):
    finding = only(check("header_row"))
    assert "row of pad or via clearances" in finding.title
    # Last pin at y = 26.35, hole radius 1.35, so the slot ends at 27.7: 2 x 7.7 = 15.4 mm.
    assert "roughly 15 mm" in finding.measured


def test_track_through_the_plane_is_named(check):
    finding = only(check("track_in_plane"))
    assert "/LED" in finding.what
    assert "/LED" in finding.fix
    assert "20 mm or more" in finding.measured  # it is 25 mm, past the search radius


def test_pair_over_one_slot_is_one_finding(check):
    finding = only(check("pair_over_slot"))
    assert {finding.net, *finding.related_nets} == {"/USB_D+", "/USB_D-"}


def test_arc_over_a_hole(check):
    # The hole covers the arc from 23.58 to 60 degrees at radius 10 mm: 6.36 mm.
    assert only(check("arc_over_hole")).measured.startswith("6.4 mm")


def test_split_between_ground_and_power(check):
    gap, note = check("split_plane").findings
    assert "split between two planes" in gap.title
    assert (note.rule_id, note.severity) == ("GND-POWER-REF", Severity.INFO)


def test_solid_power_plane_is_only_a_note(check):
    finding = only(check("power_plane"))
    assert (finding.rule_id, finding.severity) == ("GND-POWER-REF", Severity.INFO)


def test_no_plane_is_one_board_finding(check):
    finding = only(check("no_plane"))
    assert finding.rule_id == "GND-NONE"
    assert finding.x is None


def test_ground_beside_the_track_lowers_the_result(check):
    finding = only(check("slot_with_ground_beside"))
    assert (finding.severity, finding.confidence) == (Severity.LOW, Confidence.LOW)


# --- missing or doubtful data ---

def test_unfilled_zone_is_not_checked(check):
    result = check("unfilled_zone")
    assert result.status is CheckStatus.NOT_CHECKED
    assert result.findings == []
    assert "press B" in result.notes[0]


def test_old_zone_fill_is_not_a_pass(check):
    result = check("stale_fill")
    assert result.status is CheckStatus.PARTIAL
    assert "out of date" in result.notes[0]


def test_no_fast_nets(check):
    result = check("slot_under_track", Config(nets=NetConfig(guess_fast_from_names=False)))
    assert result.status is CheckStatus.NOT_CHECKED


# --- settings ---

def test_listed_net_has_high_confidence(check):
    finding = only(check("slot_under_track", Config(nets=NetConfig(fast=["USB*"]))))
    assert finding.confidence is Confidence.HIGH


def test_slow_edge_lowers_severity(check):
    # 10 ns at Er_eff = 4.5: 10 / (sqrt(4.5) / 299.792) / 6 = 235.5 mm, far above 16 mm.
    # At Er_eff = 3 it is 288.5 mm.
    slow = Config(nets=NetConfig(rise_time_ns={"USB*": 10.0}))
    finding = only(check("slot_under_track", slow))
    assert finding.severity is Severity.LOW
    assert "236 to 288 mm" in finding.why
    # 0.5 ns gives 11.8 mm, below 16 mm, so the finding keeps its severity.
    quick = Config(nets=NetConfig(rise_time_ns={"USB*": 0.5}))
    assert only(check("slot_under_track", quick)).severity is Severity.HIGH


def test_thresholds_can_be_changed(check):
    relaxed = Config(ground_gap=GroundGapConfig(min_detour_mm=17))
    assert check("slot_under_track", relaxed).findings == []


def test_muted_rule_is_counted(check):
    result = check("slot_under_track", Config(rules=RulesConfig(mute=["GND-GAP"])))
    assert result.findings == []
    assert result.muted == 1


# --- the detour measurement on its own ---

def test_detour_uses_the_nearer_end():
    slot = box(0, -3, 1, 9)
    assert detour_around(LineString([(0, 0), (1, 0)]), slot) == pytest.approx(6)


def test_detour_is_zero_at_the_edge_of_a_hole():
    assert detour_around(LineString([(0, 0), (1, 0)]), box(0, 0, 1, 9)) == 0


def test_round_hole_never_exceeds_its_diameter():
    # This is the reason for the 3 mm default: a 3 mm clearance hole gives 3 mm at most.
    hole = LineString([(0, 0), (0, 0.0001)]).buffer(1.5)
    assert detour_around(LineString([(-1.5, 0), (1.5, 0)]), hole) <= 3.01


def test_every_finding_is_complete(check):
    for name in ("slot_under_track", "no_plane", "power_plane", "demo", "split_plane"):
        for finding in check(name).findings:
            for part in ("title", "measured", "limit", "what", "why", "fix", "bench_test"):
                assert getattr(finding, part).strip(), (name, part)
