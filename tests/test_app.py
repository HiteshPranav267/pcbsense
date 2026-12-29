"""The interactive page: trying repairs, the data it draws, and who may talk to the server."""

import http.client
import json
import os
import shutil
import subprocess
import threading
import tomllib
from pathlib import Path

import pytest
from shapely.geometry import LineString

from pcbsense.app.scene import board_scene, signal_routes
from pcbsense.app.server import PAGES, make_server
from pcbsense.app.session import Session, call, to_toml
from pcbsense.app.whatif import WhatIf, apply
from pcbsense.checks import run_checks
from pcbsense.config import Config, load_config, parse_config
from pcbsense.copper import Copper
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


# ---- data for the 3D view

def test_depths_of_the_copper_layers(board_path):
    scene = board_scene(load_board(board_path("solid_stack")), Config())
    # Mask 0.01. Then 0.035 + 0.1, 0.035 + 1.2 and 0.035 + 0.1 mm more for each next layer.
    assert [layer["depth"] for layer in scene["layers"]] == [0.01, 0.145, 1.38, 1.515]
    # Without a stackup, the two layers are as far apart as the board is thick.
    plain = board_scene(load_board(board_path("solid_plane")), Config())
    assert [layer["depth"] for layer in plain["layers"]] == [0, 1.6]


def test_holes_know_their_layers(board_path):
    scene = board_scene(load_board(board_path("solid_stack")), Config())
    usb = [net["name"] for net in scene["nets"]].index("/USB_D+")
    assert [usb, 50, 20, 0.4, 0, 3] in scene["holes"]  # the via
    assert [hole[1:] for hole in scene["holes"]] == [
        [50, 20, 0.4, 0, 3], [5, 5, 1, 0, 3], [5, 7.54, 1, 0, 3]
    ]


def test_part_bodies(board_path):
    scene = board_scene(load_board(board_path("solid_stack")), Config())
    parts = {part["ref"]: part for part in scene["parts"]}
    assert sorted(parts) == ["J1", "U1", "U2"]  # U3 is not fitted
    # U1: 4 x 2 mm on the Fab layer, turned by 90 degrees around (20, 10): now 2 x 4 mm.
    ring = parts["U1"]["ring"]
    assert (min(ring[::2]), max(ring[::2]), min(ring[1::2]), max(ring[1::2])) == (19, 21, 8, 12)
    # U2 has no drawing, so the pads count: from 40 - 2 - 0.5 to 40 + 2 + 0.5.
    ring = parts["U2"]["ring"]
    assert (min(ring[::2]), max(ring[::2]), min(ring[1::2]), max(ring[1::2])) == (
        37.5, 42.5, 9.5, 10.5
    )
    assert [parts[ref]["back"] for ref in ("U1", "U2")] == [False, True]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_camera():
    test = ROOT / "tests" / "camera.test.mjs"
    done = subprocess.run(["node", "--test", str(test)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout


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


def test_watching_a_folder_with_gerber_files(tmp_path):
    from pcbsense.parser.fabrication import unpack

    folder = tmp_path / "gerber"
    folder.mkdir()
    export = ROOT / "tests" / "gerber" / "x2-demo.zip"
    for name, data in unpack({export.name: export.read_bytes()}).items():
        (folder / name).write_bytes(data)
    server = make_server(Config(), folder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        first = json.loads(ask(server, "GET", "/watched?since=0", **key(server))[1])
        assert first["name"] == "gerber" and "demo-F_Cu.gtl" in first["files"]
        opened = ask(server, "POST", "/call/open_files", json.dumps(first), **key(server))[1]
        assert len(titles(json.loads(opened))) == 2
        since = f"/watched?since={first['stamp']}"
        assert "files" not in json.loads(ask(server, "GET", since, **key(server))[1])
        (folder / "demo-F_Cu.gtl").unlink()  # any change counts, also a file that is gone
        assert "files" in json.loads(ask(server, "GET", since, **key(server))[1])
    finally:
        server.shutdown()
        server.server_close()


def test_mistakes_get_a_readable_answer(server):
    for path, body in [
        ("/call/open", json.dumps({"name": "x", "text": "hello"})), ("/call/open", "{}"),
        ("/call/check", "[1]"), ("/call/nothing", "{}"), ("/call/check", "not json"),
    ]:
        answer, text = ask(server, "POST", path, body, **key(server))
        assert answer.status == 400, path
        assert json.loads(text)["error"]


# ---- currents

RAILS = {
    "+5V": {"source": "J1", "loads": {"J2": 2, "U1": 0.5}, "volts": None},
    "+3V3": {"source": "U1", "loads": {"U2": 0.5}},
}


@pytest.fixture
def power(board_path):
    session = Session()
    session.open_text("p.kicad_pcb", board_path("demo-power").read_text(encoding="utf-8"))
    return session


FAR = "U2: the nearest capacitor on +3V3 is far away"


def test_the_page_offers_the_supply_nets(power):
    answer = power.check({})
    assert answer["results"][1]["status"] == "not checked"
    five = next(rail for rail in answer["rails"] if rail["name"] == "+5V")
    assert (five["volts"], five["width"], five["given"]) == (5, 0.3, None)
    assert [part["ref"] for part in five["parts"]] == ["J1", "J2", "U1", "C1"]
    assert "GND" not in [rail["name"] for rail in answer["rails"]]


def test_currents_from_the_page(power):
    assert len(titles(power.check({"rails": RAILS}))) == 4
    assert titles(power.check({"rails": {**RAILS, "+5V": None}})) == [
        "+3V3 loses too much voltage on the way to U2", FAR
    ]


def test_a_wider_track_repairs_it(power):
    def tried(**widths):
        names = {"five": "+5V", "three": "+3V3"}
        change = {"widths": {names[key]: mm for key, mm in widths.items()}}
        return power.check({"rails": RAILS, "whatif": change})

    assert titles(tried(five=0.8)) == [
        "+3V3 loses too much voltage on the way to U2", FAR
    ]
    good = tried(five=0.8, three=0.3)
    assert titles(good) == [FAR]  # a wider track does not bring the capacitor closer
    assert good["too_close"] == []
    # /LED_DATA has a corner at (50, 7.6). +5V slants down there, 4 mm across for 2 mm down, so
    # the corner is 1.6 * 4 / sqrt(20) = 1.431 mm from its centre line. Less half of the
    # 0.25 mm track and 0.2 mm clearance, 1.106 mm is left: a track of 2.21 mm.
    assert tried(five=2.2)["too_close"] == []
    assert tried(five=2.22)["too_close"] == [
        {"net": "+5V", "width": 2.22, "others": ["/LED_DATA"]}
    ]


def test_ground_copper_moves_away_from_a_wider_track(board_path):
    board = load_board(board_path("track_in_plane"))
    wide = apply(board, Config(), WhatIf(widths=(("/LED", 2.0),)))
    before, after = (Copper(b).fills("B.Cu", lambda net: net == "GND") for b in (board, wide))
    led = LineString([(30, 8), (30, 32)])
    assert after.area < before.area
    assert after.distance(led) == pytest.approx(1.5, abs=0.02)  # half of 2 mm, and 0.5 mm


def test_saved_currents_can_be_read_again(power, tmp_path):
    power.check({"rails": RAILS})
    file = tmp_path / "mine.toml"
    file.write_text(power.settings(), encoding="utf-8")
    assert load_config(file) == power.config
    assert '[power.rails."+5V"]' in file.read_text(encoding="utf-8")


# ---- files that must stay the same

@pytest.mark.parametrize("name", ["demo", "demo-fixed", "demo-power"])
def test_the_page_uses_the_example_boards(name):
    file = f"{name}.kicad_pcb"
    assert (WEB / file).read_text(encoding="utf-8") == (ROOT / "examples" / file).read_text(
        encoding="utf-8"
    )


def test_the_page_loads_nothing_from_other_addresses():
    for file in WEB.glob("*.*s"):
        text = file.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        assert "http" not in text, file.name
