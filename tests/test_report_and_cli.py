import json
from html.parser import HTMLParser

import pytest

from pcbsense.checks import run_checks
from pcbsense.cli import main
from pcbsense.config import Config
from pcbsense.parser import load_board
from pcbsense.report.html_report import to_html


class _TagCheck(HTMLParser):
    """Fails if a tag is not closed in order."""

    VOID = {"meta", "input", "br", "hr", "img", "link"}  # noqa: RUF012

    def __init__(self):
        super().__init__()
        self.open = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open.pop() == tag


def html_for(path) -> str:
    board = load_board(path)
    return to_html(board, run_checks(board, Config()), Config())


@pytest.mark.parametrize(
    "name", ["demo", "solid_plane", "unfilled_zone", "no_plane", "stale_fill"]
)
def test_html_is_well_formed_and_offline(board_path, name):
    html = html_for(board_path(name))
    checker = _TagCheck()
    checker.feed(html)
    assert checker.open == []
    assert "<script" not in html
    assert "http" not in html.replace("http://www.w3.org/2000/svg", "")


def test_html_escapes_names_from_the_board(board_path, tmp_path):
    text = board_path("slot_under_track").read_text(encoding="utf-8")
    path = tmp_path / "x.kicad_pcb"
    path.write_text(text.replace("/USB_D+", "/USB<img src=x>_D+"), encoding="utf-8")
    html = html_for(path)
    assert "<img" not in html
    assert "&lt;img" in html


def test_check_writes_all_outputs(board_path, tmp_path, capsys):
    out = tmp_path / "new folder"
    code = main([
        "check", str(board_path("demo")), "--out", str(out / "r.html"),
        "--json", str(out / "r.json"), "--checklist", str(out / "c.md"),
    ])
    assert code == 0
    data = json.loads((out / "r.json").read_text(encoding="utf-8"))
    findings = data["checks"][0]["findings"]
    assert [f["rule_id"] for f in findings] == ["GND-GAP", "GND-GAP"]
    assert str(board_path("demo").parent) not in (out / "r.json").read_text(encoding="utf-8")
    checklist = (out / "c.md").read_text(encoding="utf-8")
    assert "- [ ] Finding 1, " in checklist
    assert "2." in capsys.readouterr().out


def test_info(board_path, capsys):
    assert main(["info", str(board_path("header_row"))]) == 0
    out = capsys.readouterr().out
    assert "1 with 6 pads" in out
    assert "B.Cu" in out


def test_info_says_when_zones_are_unfilled(board_path, capsys):
    main(["info", str(board_path("unfilled_zone"))])
    assert "No zone is filled" in capsys.readouterr().out


@pytest.mark.parametrize(("name", "level", "code"), [
    ("slot_under_track", "high", 1), ("solid_plane", "low", 0), ("power_plane", "low", 0),
])
def test_fail_on(board_path, name, level, code):
    assert main(["check", str(board_path(name)), "--fail-on", level]) == code


def test_errors_use_exit_code_2(tmp_path, board_path, capsys):
    assert main(["info", str(tmp_path / "none.kicad_pcb")]) == 2
    assert main(["check", str(board_path("demo")), "--config", str(tmp_path / "none.toml")]) == 2
    assert "error:" in capsys.readouterr().err


def test_never_overwrites_the_board(tmp_path, board_path):
    copy = tmp_path / "b.kicad_pcb"
    copy.write_bytes(board_path("demo").read_bytes())
    assert main(["check", str(copy), "--out", str(copy)]) == 2
    assert copy.read_bytes() == board_path("demo").read_bytes()
