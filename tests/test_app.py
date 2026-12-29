"""The interactive page: trying repairs, the data it draws, and who may talk to the server."""

import http.client
import json
import os
import threading
import tomllib
from pathlib import Path

import pytest
from shapely.geometry import LineString

from pcbsense.app.scene import signal_routes
from pcbsense.app.server import PAGES, make_server
from pcbsense.app.session import Session, call, to_toml
from pcbsense.app.whatif import WhatIf, apply
from pcbsense.checks import run_checks
from pcbsense.config import Config, load_config, parse_config
from pcbsense.parser import BoardError, load_board

ROOT = Path(__file__).parents[1]
WEB = ROOT / "src" / "pcbsense" / "app" / "web"
LED = [["/LED_EN", "B.Cu"]]
ALL_BOARDS = sorted(p.stem for p in (ROOT / "tests" / "boards").glob("*.kicad_pcb"))


def facts(result) -> list[tuple]:
    return [(f.rule_id, f.title, f.severity, f.measured) for f in result.findings]


@pytest.fixture
def session(board_path):
    session = Session()
    session.open_text("demo.kicad_pcb", board_path("demo").read_text(encoding="utf-8"))
    return session


def titles(answer) -> list[str]:
    return [f["title"] for r in answer["results"] for f in r["findings"]]


# ---- trying a repair

@pytest.mark.parametrize("name", ALL_BOARDS)
def test_refilling_with_the_same_clearance_changes_nothing(board_path, name):
    board = load_board(board_path(name))
    same = WhatIf(clearance=max((z.clearance for z in board.zones), default=0.5))
    assert facts(run_checks(apply(board, Config(), same), Config())[0]) == facts(
        run_checks(board, Config())[0]
    )


def test_each_repair_closes_its_own_gap(session):
    assert len(titles(session.check({}))) == 2
    assert titles(session.check({"whatif": {"removed": LED}})) == [
        "/SPI_CLK crosses a row of pad or via clearances"
    ]
    assert titles(session.check({"whatif": {"clearance": 0.2}})) == [
        "/USB_D-, /USB_D+ cross a slot cut by another track"
    ]


def test_both_repairs_agree_with_the_really_repaired_board(session, check):
    assert titles(session.check({"whatif": {"removed": LED, "clearance": 0.2}})) == []
    assert check("demo-fixed").findings == []


def test_pins_stay_a_wall_until_copper_fits_between_them(session):
    # Round pads of 1.7 mm, 2.54 mm apart, leave 0.84 mm free. The zone needs copper at least
    # 0.25 mm wide, so it fits up to a clearance of (0.84 - 0.25) / 2 = 0.295 mm.
    assert not any("SPI_CLK" in t for t in titles(session.check({"whatif": {"clearance": 0.29}})))
    # Just above that, the break is shorter than min_gap_mm (0.2 mm) and is ignored. At 0.35 the
    # circles have a radius of 1.2 mm. The opening is 0.25 mm wide where
    # 2.54 - 2 * sqrt(1.2^2 - x^2) = 0.25, which gives x = 0.36 on each side: long enough.
    assert any("SPI_CLK" in t for t in titles(session.check({"whatif": {"clearance": 0.35}})))


def test_the_board_itself_is_never_changed(session):
    before = repr(session.board)
    session.check({"whatif": {"removed": LED, "clearance": 0.2}})
    assert repr(session.board) == before
    assert "2 findings" in session.report()  # the report is about the real board


# ---- what the page draws

def test_return_current_goes_around_the_gap_and_the_signal_does_not(board_path):
    board = load_board(board_path("slot_under_track"))
    results = run_checks(board, Config())
    route = signal_routes(board, results)[0]
    signal, back = (
        LineString(list(zip(route[k][::2], route[k][1::2], strict=True)))
        for k in ("signal", "return")
    )
    assert route["findings"] == [1]
    assert back.length > signal.length + 10
    assert back.coords[0] == signal.coords[0]
    assert back.coords[-1] == signal.coords[-1]


def test_without_a_gap_both_ways_are_the_same(board_path):
    board = load_board(board_path("solid_plane"))
    for route in signal_routes(board, run_checks(board, Config())):
        assert route["signal"] == route["return"]


def test_every_gap_has_a_way_around(board_path):
    for name in ALL_BOARDS:
        for finding in run_checks(load_board(board_path(name)), Config())[0].findings:
            if finding.rule_id == "GND-GAP":
                assert len(finding.return_paths) == len(finding.gap_paths)


@pytest.mark.parametrize("name", ALL_BOARDS)
def test_every_answer_can_be_sent_as_json(board_path, name):
    text = board_path(name).read_text(encoding="utf-8")
    json.dumps(call(Session(), "open", {"name": name, "text": text}), allow_nan=False)


# ---- choices

def test_marking_nets_and_saving_the_settings(session, tmp_path):
    answer = session.check({"ignore": ["/SPI_CLK"], "fast": ["/LED_EN"], "limits": {
        "min_detour_mm": 4,
    }})
    fast = {n["name"] for n in answer["nets"] if n["fast"]}
    assert "/LED_EN" in fast and "/SPI_CLK" not in fast
    path = tmp_path / "pcbsense.toml"
    path.write_text(session.settings(), encoding="utf-8")
    assert load_config(path) == session.config


def test_a_net_name_with_brackets_is_not_a_pattern(session):
    session.check({"fast": ["/DATA[7]"]})
    assert session.config.nets.fast == ["/DATA[[]7]"]


def test_settings_file_keeps_rise_times():
    config = parse_config({"nets": {"rise_time_ns": {'odd "name"*': 0.5}}})
    assert parse_config(tomllib.loads(to_toml(config))) == config


def test_a_broken_file_leaves_the_old_board_open(session):
    with pytest.raises(BoardError):
        session.open_text("x.kicad_pcb", "hello")
    assert session.board.path.name == "demo.kicad_pcb"


# ---- the server

@pytest.fixture
def server(board_path, tmp_path):
    board = tmp_path / "mine.kicad_pcb"
    board.write_bytes(board_path("demo").read_bytes())
    server = make_server(Config(), board)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server, method, path, body=None, **headers):
    port = server.server_address[1]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(method, path, body, {"Host": f"127.0.0.1:{port}", **headers})
    answer = connection.getresponse()
    return answer, answer.read()


def key(server) -> dict[str, str]:
    return {"X-PCBSense": server.RequestHandlerClass.app.secret}


def test_only_this_computer_can_connect(server):
    assert server.server_address[0] == "127.0.0.1"


def test_every_file_of_the_page_is_served(server):
    for page in ("", *PAGES):
        answer, body = ask(server, "GET", f"/{page}")
        assert answer.status == 200, page
        assert body
        assert "default-src 'self'" in answer.headers["Content-Security-Policy"]
    assert {p.relative_to(WEB).as_posix() for p in WEB.rglob("*") if p.is_file()} - {
        "worker.js", "fonts/OFL.txt"
    } == set(PAGES)


@pytest.mark.parametrize("path", ["/../server.py", "/worker.js", "/%2e%2e/server.py", "/C:/x"])
def test_nothing_else_is_served(server, path):
    assert ask(server, "GET", path)[0].status == 404


def test_other_web_pages_cannot_use_it(server):
    assert ask(server, "POST", "/call/report", "{}")[0].status == 403
    assert ask(server, "GET", "/watched")[0].status == 403
    assert ask(server, "GET", "/", Host="evil.example")[0].status == 403


def test_watching_a_board_that_kicad_saves(server):
    app = server.RequestHandlerClass.app
    first = json.loads(ask(server, "GET", "/watched?since=0", **key(server))[1])
    assert first["name"] == "mine.kicad_pcb" and "kicad_pcb" in first["text"]
    again = json.loads(ask(server, "GET", f"/watched?since={first['stamp']}", **key(server))[1])
    assert "text" not in again
    app.watched.write_bytes((ROOT / "examples" / "demo-fixed.kicad_pcb").read_bytes())
    os.utime(app.watched, ns=(1, 1))
    assert "text" in json.loads(
        ask(server, "GET", f"/watched?since={first['stamp']}", **key(server))[1]
    )


def test_mistakes_get_a_readable_answer(server):
    for path, body in [
        ("/call/open", json.dumps({"name": "x", "text": "hello"})), ("/call/open", "{}"),
        ("/call/check", "[1]"), ("/call/nothing", "{}"), ("/call/check", "not json"),
    ]:
        answer, text = ask(server, "POST", path, body, **key(server))
        assert answer.status == 400, path
        assert json.loads(text)["error"]


# ---- files that must stay the same

@pytest.mark.parametrize("name", ["demo", "demo-fixed"])
def test_the_page_uses_the_example_boards(name):
    file = f"{name}.kicad_pcb"
    assert (WEB / file).read_text(encoding="utf-8") == (ROOT / "examples" / file).read_text(
        encoding="utf-8"
    )


def test_the_page_loads_nothing_from_other_addresses():
    for file in WEB.glob("*.*s"):
        text = file.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        assert "http" not in text, file.name
