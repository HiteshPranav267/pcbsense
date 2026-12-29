"""Whole boards from Gerber files, and what the command line and the page do with them.

The files in tests/gerber were written by KiCad 10 from boards in tests/boards (see
export_gerber.sh). So there is a known right answer: the same as for the KiCad board.
The other boards here are written by hand.
"""

import base64
import io
import json
import math
import zipfile
from pathlib import Path

import pytest
from shapely.geometry import Polygon

from pcbsense.app.session import Session, call
from pcbsense.checks import run_checks
from pcbsense.cli import main
from pcbsense.config import Config, ConfigError, GerberConfig, NetConfig, load_config, parse_config
from pcbsense.model import CheckStatus
from pcbsense.parser import BoardError, load_board, open_files, rename
from pcbsense.parser.fabrication import largest_unnamed

GERBER = Path(__file__).parent / "gerber"
HEAD = "%FSLAX33Y33*%%MOMM*%%ADD10C,0.2*%%ADD11C,1*%%ADD12C,0.6*%"
EDGE = HEAD + "D10*X0Y0D02*X10000D01*Y10000D01*X0D01*Y0D01*M02*"
PLANE = "G36*X500Y500D02*G01X9500D01*Y9500D01*X500D01*Y500D01*G37*"
TOP = HEAD + "D11*X2000Y5000D03*X8000D03*D10*X2000Y5000D02*G01X8000D01*M02*"
VIA = "M48\nMETRIC\nT1C0.3\n%\nT1\nX2.0Y5.0\nX8.0Y5.0\nM30\n"


def small(**files: str) -> dict[str, bytes]:
    """A 10 x 10 mm board: two pads and a track on top, a plane below, two holes."""
    parts = {"gko": EDGE, "gtl": TOP, "gbl": HEAD + PLANE + "M02*", "drl": VIA, **files}
    return {f"b.{kind}": text.encode() for kind, text in parts.items() if text}


def copper(board, layer: str) -> float:
    return sum(Polygon(s.points, s.holes).area for s in board.copper_shapes if s.layer == layer)


def facts(result) -> list[tuple]:
    return [(f.rule_id, f.title, f.severity, f.confidence, f.net, f.layer, f.measured,
             None if f.x is None else (round(f.x, 2), round(f.y, 2))) for f in result.findings]


def gap_check(board, config: Config | None = None):
    return run_checks(board, config or Config())[0]


# --------------------------------------------------------------------------- the same answers
@pytest.mark.parametrize("name", sorted(p.stem[3:] for p in GERBER.glob("x2-*.zip")))
def test_x2_gives_the_same_findings_as_the_kicad_board(board_path, name):
    board = load_board(GERBER / f"x2-{name}.zip")
    here, there = gap_check(board), gap_check(load_board(board_path(name)))
    assert here.status is there.status is CheckStatus.CHECKED
    assert facts(here) == facts(there)
    assert board.warnings == []
    assert board.from_gerber and not board.unnamed


def test_plain_files_with_a_netlist_give_the_same_findings(board_path):
    here = gap_check(load_board(GERBER / "plain-demo.zip"))
    assert facts(here) == facts(gap_check(load_board(board_path("demo"))))
    assert len(here.findings) == 2


def without_netlist() -> dict[str, bytes]:
    with zipfile.ZipFile(GERBER / "plain-demo.zip") as archive:
        return {n: archive.read(n) for n in archive.namelist() if not n.endswith(".d356")}


def test_without_names_nothing_is_guessed():
    board = open_files("demo", without_netlist())
    result = gap_check(board)
    assert result.status is CheckStatus.NOT_CHECKED
    assert result.findings == []
    assert "These files do not say what the nets are called" in board.warnings[0]
    assert "which copper is ground" in " ".join(result.notes)


def test_names_given_by_hand_give_the_same_findings(board_path):
    real = load_board(board_path("demo"))
    names: dict[str, list[str]] = {}
    for pad in real.pads:  # one place for each net, as somebody would tap them
        if pad.net:
            layer = "B.Cu" if pad.layers == ("B.Cu",) else "F.Cu"
            names.setdefault(pad.net, [f"{layer} {pad.at[0]:.3f} {-pad.at[1]:.3f}"])
    board = rename(open_files("demo", without_netlist()), names)
    assert not any("do not say" in w for w in board.warnings)
    assert facts(gap_check(board)) == facts(gap_check(real))


def test_the_example_can_be_used():
    examples = GERBER.parents[1] / "examples"
    config = load_config(examples / "demo-gerber.toml")
    result = gap_check(load_board(examples / "demo-gerber.zip", config.gerber), config)
    assert [f.title.split(" cross")[0] for f in result.findings] == ["USB_D-, USB_D+", "SPI_CLK"]


# --------------------------------------------------------------------------- reading a set
def test_what_is_in_a_small_board():
    board = open_files("b", small(drl=VIA.replace("C0.3", "C0.7")))  # too wide for a via
    assert board.copper_layers == ["F.Cu", "B.Cu"]
    assert len(board.vias) == 0 and len(board.pads) == 2 and len(board.tracks) == 1
    [track] = board.tracks
    assert (track.start, track.end, track.width) == ((2, -5), (8, -5), 0.2)
    assert board.nets == ["Net 1"]  # both holes go through the plane, so all is one net
    assert board.unnamed == {"Net 1"}
    assert copper(board, "B.Cu") == pytest.approx(81)
    assert board.shown(2, -5) == (2, 5)  # places are shown as the Gerber files have them


def test_holes_join_layers_only_if_they_are_plated():
    text = VIA.replace("T1C0.3", ";TYPE=NON_PLATED\nT1C0.3")
    assert len(open_files("b", small(drl=text)).nets) == 2


def test_small_round_pads_with_a_small_hole_are_vias():
    board = open_files("b", small(gtl=TOP.replace("D11*X2000Y5000D03*X8000D03*",
                                                  "D12*X2000Y5000D03*X8000D03*")))
    assert [(v.at, v.size, v.drill) for v in board.vias] == [((2, -5), 0.6, 0.3),
                                                             ((8, -5), 0.6, 0.3)]


def test_missing_drill_file_is_said_but_an_empty_one_is_fine():
    assert any("no drill file" in w for w in open_files("b", small(drl="")).warnings)
    empty = open_files("b", small(drl="M48\nMETRIC\n%\nT0\nM30\n"))
    assert not any("no drill file" in w for w in empty.warnings)


def test_rubbing_out():
    """A disc of 2 mm is rubbed out of the plane, then a line of copper is drawn through it."""
    body = PLANE + "%LPC*%%ADD20C,2*%D20*X5000Y5000D03*%LPD*%D10*X4000Y5000D02*G01X6000D01*M02*"
    board = open_files("b", small(gbl=HEAD + body))
    assert copper(board, "B.Cu") == pytest.approx(81 - math.pi, rel=0.001)
    assert sum(t.layer == "B.Cu" for t in board.tracks) == 1  # it was drawn later, so it stays


def test_a_negative_plane_is_turned_around():
    negative = HEAD + "%IPNEG*%%ADD20C,2*%D20*X5000Y5000D03*M02*"
    board = open_files("b", small(gbl=negative))
    assert copper(board, "B.Cu") == pytest.approx(100 - math.pi, rel=0.001)
    assert any("negative" in w for w in board.warnings)


def test_holes_that_do_not_fit_are_not_used():
    other = VIA.replace("X2.0Y5.0", "X102.0Y3.0").replace("X8.0Y5.0", "X133.0Y71.0")
    board = open_files("b", small(drl=other))
    assert any("do not fit the copper" in w for w in board.warnings)
    assert board.vias == [] and len(board.nets) == 2


def test_a_netlist_of_another_board_is_not_used():
    line = "327GND              U1    -{0}          A01X+{1:06d}Y+{1:06d}X0100Y0100R000 S2      \n"
    other = "P  UNITS CUST 0\n" + "".join(line.format(n, 90000 + 700 * n * n) for n in range(1, 7))
    board = open_files("b", small(ipc=other))
    assert any("does not fit the copper" in w for w in board.warnings)
    assert "GND" not in board.nets


def test_no_outline():
    board = open_files("b", small(gko=""))
    assert any("Its size was estimated" in w for w in board.warnings)


def test_the_drawing_frame_is_not_the_edge():
    frame = "D10*X-50000Y-50000D02*X50000D01*Y50000D01*X-50000D01*Y-50000D01*M02*"
    board = open_files("b", small(gko=EDGE.replace("M02*", frame)))
    assert Polygon(board.edge_paths[0]).area == pytest.approx(100)


def test_a_missing_inner_layer_is_said():
    x2 = "%TF.FileFunction,Copper,{}*%"
    board = open_files("b", small(gtl=x2.format("L1,Top") + TOP,
                                  gbl=x2.format("L4,Bot") + HEAD + PLANE + "M02*"))
    assert any("L2, L3 is missing" in w for w in board.warnings)


# --------------------------------------------------------------------------- opening things
def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_folder_zip_and_zip_in_a_zip(tmp_path):
    for name, data in small().items():
        path = tmp_path / "set" / "out" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (tmp_path / "set.zip").write_bytes(zipped({"in.zip": zipped(small())}))
    for path in (tmp_path / "set", tmp_path / "set.zip"):
        board = load_board(path)
        assert board.path == path
        assert len(board.tracks) == 1


def test_a_kicad_board_beside_the_gerber_files_is_used(board_path):
    board = open_files("x", {**small(), "b.kicad_pcb": board_path("solid_plane").read_bytes()})
    assert not board.from_gerber
    assert "PCBSense used b.kicad_pcb" in board.warnings[-1]


@pytest.mark.parametrize(("files", "message"), [
    ({"b.gtl": TOP.encode()}, "only one Gerber file"),
    ({"notes.txt": b"hello"}, "No Gerber files"),
    ({"b.zip": b"PK\x03\x04 broken"}, "damaged"),
    (small(gtl=TOP.replace("%ADD11C,1*%", "")), "never says what that is"),
    (small(gtl=HEAD + "M02*", gbl=HEAD + "M02*"), "are empty"),
])
def test_what_cannot_be_opened_is_explained(files, message):
    with pytest.raises(BoardError, match=message):
        open_files("b", files)


def test_a_zip_that_would_fill_the_memory_is_refused(monkeypatch):
    monkeypatch.setattr("pcbsense.parser.fabrication.MOST_BYTES", 1000)
    with pytest.raises(BoardError, match="too large"):
        open_files("b", {"b.zip": zipped({"b.gtl": b" " * 5000})})


# --------------------------------------------------------------------------- names by the user
def test_the_largest_copper_can_be_named_from_its_own_place():
    board = open_files("b", small(drl=""))
    net, place, area = largest_unnamed(board)
    assert (net, area) == ("Net 1", pytest.approx(81))
    named = rename(board, {"GND": [place]})
    assert {s.net for s in named.copper_shapes if s.layer == "B.Cu"} == {"GND"}
    assert "GND" in named.nets and net not in named.unnamed
    assert net in board.unnamed  # the board that was given is not changed


def test_a_place_without_copper_is_said():
    board = rename(open_files("b", small()), {"GND": ["B.Cu 0.1 0.1"]})
    assert "no copper at the place given for GND" in board.warnings[-1]
    with pytest.raises(BoardError, match="not a place"):
        rename(board, {"GND": ["bottom left"]})


def test_unnamed_copper_under_a_fast_track_is_no_finding():
    """Ground is known on the left half only. The rest has no name, so it is not judged."""
    halves = ("D11*X2000Y2000D03*X8000D03*G36*X500Y500D02*G01X4500D01*Y9500D01*X500D01*Y500D01*G37*"
              "G36*X5500Y500D02*G01X9500D01*Y9500D01*X5500D01*Y500D01*G37*")
    board = open_files("b", small(gbl=HEAD + halves + "M02*", drl=""))
    board = rename(board, {"GND": ["B.Cu 2.0 2.0"], "CLK": ["F.Cu 5.0 5.0"]})
    result = gap_check(board, Config(nets=NetConfig(fast=["CLK"])))
    assert result.status is CheckStatus.PARTIAL
    assert result.findings == []
    assert "1 place(s) were not judged" in result.notes[0]
    assert 'GND = ["B.Cu 7.50 5.00"]' in result.notes[0]  # the middle of the other half


# --------------------------------------------------------------------------- settings
def test_settings(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[gerber.names]\nGND = ["B.Cu 2 2"]\n[gerber.layers]\n"pwr.art" = "In1.Cu"\n',
                    encoding="utf-8")
    assert load_config(path).gerber == GerberConfig({"GND": ["B.Cu 2 2"]}, {"pwr.art": "In1.Cu"})


@pytest.mark.parametrize("gerber", [
    {"names": {"GND": "B.Cu 2 2"}}, {"names": {"GND": []}}, {"names": {"GND": [2]}},
    {"layers": {"a": "Top"}}, {"layers": {"a": "In0.Cu"}}, {"layer": {}},
])
def test_wrong_settings_are_errors(gerber):
    with pytest.raises(ConfigError):
        parse_config({"gerber": gerber})


# --------------------------------------------------------------------------- command line
def unclear() -> dict[str, bytes]:
    inner = (HEAD + PLANE + "M02*").encode()
    return {"top.art": TOP.encode(), "gnd2.art": inner, "layer3.art": inner,
            "bottom.art": inner, "outline.art": EDGE.encode(), "b.drl": VIA.encode()}


def test_check_a_zip(tmp_path, capsys):
    out, data = tmp_path / "r.html", tmp_path / "r.json"
    assert main(["check", str(GERBER / "x2-slot_under_track.zip"), "--out", str(out),
                 "--json", str(data)]) == 0
    assert "F.Cu at (30.0, -20.0)" in capsys.readouterr().out
    found = json.loads(data.read_text(encoding="utf-8"))
    assert found["board"]["from_gerber"] is True and found["board"]["unnamed_nets"] == []
    [finding] = [f for r in found["checks"] for f in r["findings"]]
    assert (finding["x"], finding["y"]) == (30, -20)  # Y up, as in a Gerber viewer
    assert "/USB_D+" in out.read_text(encoding="utf-8")


def test_info_of_a_zip(capsys):
    assert main(["info", str(GERBER / "plain-demo.zip")]) == 0
    text = capsys.readouterr().out
    assert "Gerber files" in text and "with a name" in text


def test_the_command_line_says_how_to_name_the_layers(tmp_path, capsys):
    (tmp_path / "b.zip").write_bytes(zipped(unclear()))
    assert main(["info", str(tmp_path / "b.zip")]) == 2
    help_text = capsys.readouterr().err
    assert "[gerber.layers]" in help_text and '"gnd2.art" = "?"' in help_text
    # Fill in the form exactly as it was printed.
    form = help_text[help_text.index("[gerber.layers]"):help_text.index("Use F.Cu")]
    form = form.replace('"gnd2.art" = "?"', '"gnd2.art" = "In1.Cu"').replace(
        '"layer3.art" = "?"', '"layer3.art" = "In2.Cu"')
    (tmp_path / "c.toml").write_text(form, encoding="utf-8")
    assert main(["info", str(tmp_path / "b.zip"), "--config", str(tmp_path / "c.toml")]) == 0


# --------------------------------------------------------------------------- the page
def coded(files: dict[str, bytes]) -> dict[str, str]:
    return {name: base64.b64encode(data).decode() for name, data in files.items()}


def test_the_page_asks_for_ground_and_for_a_fast_net():
    session = Session()
    first = session.open_files("b", coded(small(drl="")))
    assert first["gerber"] and len(first["unnamed"]) == 2
    assert first["results"][0]["status"] == "not checked"
    ground = {"gerber": {"names": {"GND": [first["largest"]["place"]]}}}
    second = session.check(ground)
    assert second["largest"] is None or second["largest"]["net"] != "GND"
    [track] = [n["name"] for n in second["nets"]]
    third = session.check({**ground, "fast": [track]})
    assert third["results"][0]["status"] == "checked"
    assert json.dumps(third)
    assert "[gerber.names]" in session.settings()


def test_the_page_asks_which_file_is_which_layer():
    session = Session()
    question = call(session, "open_files", {"name": "b", "files": coded(unclear())})
    assert "question" in question
    said = {f["name"]: f["layer"] for f in question["files"]}
    assert (said["top.art"], said["gnd2.art"], said["outline.art"]) == ("F.Cu", "", "outline")
    said |= {"gnd2.art": "In1.Cu", "layer3.art": "In2.Cu"}
    answer = call(session, "open_files", {
        "name": "b", "files": coded(unclear()), "choices": {"gerber": {"layers": said}}
    })
    assert [layer["name"] for layer in answer["scene"]["layers"]] == [
        "F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
