"""Takes the screenshots for the manual from real PCBSense reports.

    uv run --with playwright python docs/manual/screenshots.py

It uses the Microsoft Edge that comes with Windows, so no browser has to be downloaded.
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from pcbsense.app.server import make_server
from pcbsense.cli import main
from pcbsense.config import Config

ROOT = Path(__file__).parents[2]
FIGURES = Path(__file__).parent / "figures"
WIDTH = 900


def crop(page: Page, name: str, first: str, last: str, pad: int = 14) -> None:
    """Save the part of the page from the element `first` to the element `last`."""
    top = page.locator(first).first.bounding_box()
    end = page.locator(last).first.bounding_box()
    y = max(0, top["y"] - pad)
    height = end["y"] + end["height"] + pad - y
    page.screenshot(
        path=FIGURES / f"{name}.png",
        full_page=True,
        clip={"x": 0, "y": y, "width": WIDTH, "height": height},
    )
    print(f"{name}: {WIDTH} x {height:.0f}")


def interactive_page(page: Page) -> None:
    """The interactive page: at the start, while a signal runs, and with a repair."""
    server = make_server(Config())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page.set_viewport_size({"width": 1180, "height": 790})
    page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
    page.wait_for_selector("html[data-ready]")
    page.wait_for_timeout(600)
    page.screenshot(path=FIGURES / "page_start.png")
    marks = {
        "open": "#open", "tour": "#guide h2", "layer": "#where", "marker": ".mark circle",
        "result": "#verdict", "tabs": "[role=tablist]", "send": "#send", "key": "#key",
    }
    for name, place in marks.items():  # the places for the numbers in the manual
        b = page.locator(place).first.bounding_box()
        left, right = b["x"] / 1180, (b["x"] + b["width"]) / 1180
        middle = 1 - (b["y"] + b["height"] / 2) / 790
        print(f"  {name}: x {left:.3f} to {right:.3f}, y {middle:.3f}")
    page.click("#send")
    page.wait_for_timeout(1900)
    stage = page.locator("#stage")
    stage.screenshot(path=FIGURES / "page_signal.png")
    page.locator("#guide h2", has_text="Open the problem").wait_for(timeout=20000)
    page.click(".mark")
    page.click("#problems .actions button:has-text('Try a repair')")
    page.click("#repair .strong")
    page.locator("#verdict", has_text="With your repair").wait_for()
    page.wait_for_timeout(600)
    page.screenshot(path=FIGURES / "page_repair.png")
    page.click("#repair button:has-text('Undo all')")
    page.locator("#verdict", has_text="2 problems").wait_for()
    page.click("[data-look=solid]")
    page.wait_for_timeout(1200)
    page.click("#send")
    page.locator("#story", has_text="did not notice").wait_for(timeout=20000)
    page.wait_for_timeout(400)
    stage.screenshot(path=FIGURES / "page_solid.png")
    page.click("[data-look=flat]")
    page.click("#tab-currents")
    page.click("#currents button:has-text('practice board')")
    page.locator("#verdict", has_text="4 problems").wait_for()
    page.click("#tab-currents")
    page.wait_for_timeout(600)
    page.screenshot(path=FIGURES / "page_currents.png")
    page.click("#tab-problems")
    page.click("#problems [data-finding='3'] summary")
    page.wait_for_timeout(800)
    page.screenshot(path=FIGURES / "page_capacitor.png")
    # Gerber files without names: the page asks which copper is ground.
    page.set_input_files("#file", ROOT / "examples" / "demo-gerber.zip")
    page.locator("#guide h2", has_text="Which copper is ground").wait_for()
    page.click("#guide button:has-text('Show it to me')")
    page.wait_for_timeout(800)
    page.screenshot(path=FIGURES / "page_gerber.png")
    server.shutdown()


def run() -> None:
    FIGURES.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge", args=["--enable-unsafe-swiftshader"]  # 3D without a graphics chip
        )
        page = browser.new_page(
            viewport={"width": WIDTH, "height": 1000}, device_scale_factor=2, color_scheme="light"
        )

        def report(board: Path) -> None:
            out = Path(folder) / f"{board.stem}.html"
            main(["check", str(board), "--out", str(out)])
            page.goto(out.as_uri())

        report(ROOT / "examples" / "demo.kicad_pcb")
        crop(page, "report_top", "h1", "figure:has(svg.overview)")
        crop(page, "finding", "#finding-1 h3", "#finding-1 dl")
        crop(page, "finding_header", "#finding-2 h3", "#finding-2 figure")
        crop(page, "checklist", "h2:text('Bring-up checklist')", "ul.checks >> nth=1")
        page.locator("details").evaluate("d => d.open = true")
        crop(page, "nets", "details", "details", pad=5)

        report(ROOT / "examples" / "demo-fixed.kicad_pcb")
        crop(page, "report_fixed", "h1", "figure:has(svg.overview)")

        report(ROOT / "tests" / "boards" / "unfilled_zone.kicad_pcb")
        crop(page, "not_checked", "h1", ".notice")
        interactive_page(page)
        browser.close()


if __name__ == "__main__":
    run()
