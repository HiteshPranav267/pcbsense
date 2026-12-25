"""Takes the screenshots for the manual from real PCBSense reports.

    uv run --with playwright python docs/manual/screenshots.py

It uses the Microsoft Edge that comes with Windows, so no browser has to be downloaded.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from pcbsense.cli import main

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


def run() -> None:
    FIGURES.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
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
        browser.close()


if __name__ == "__main__":
    run()
