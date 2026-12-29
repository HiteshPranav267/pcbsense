"""Builds the web version of PCBSense into _site/. GitHub Pages serves that folder.

    uv run python scripts/build_page.py
    uv run python -m http.server -d _site

It is the same page as `pcbsense open`. Instead of a local server, the Python code runs in the
browser with Pyodide (Python compiled to WebAssembly). Pyodide is copied into the site, so the
page loads nothing from other addresses. Every download is checked against a known SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

from pcbsense.app.session import Session, call

ROOT = Path(__file__).parents[1]
SOURCE = ROOT / "src" / "pcbsense"
SITE = ROOT / "_site"
VERSION = "314.0.8"
CORE = f"https://github.com/pyodide/pyodide/releases/download/{VERSION}/pyodide-core-{VERSION}.tar.bz2"
CORE_SHA256 = "ff3e5f9d9bc8e98ff30b99515535fc24d375994f47a978c61975d653e162ca37"
PACKAGES = f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full/"
NEEDED = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip",
          "pyodide-lock.json")
POLICY = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'"
)


def download(url: str, sha256: str) -> bytes:
    with urllib.request.urlopen(url) as answer:
        data = answer.read()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"{url} is not the file this script expects")
    return data


def add_python(folder: Path) -> None:
    folder.mkdir()
    with tarfile.open(fileobj=BytesIO(download(CORE, CORE_SHA256))) as archive:
        for member in archive:
            name = Path(member.name).name
            if member.isfile() and name in NEEDED:
                (folder / name).write_bytes(archive.extractfile(member).read())
    # The list of packages was in the archive checked above, so its hashes can be trusted.
    packages = json.loads((folder / "pyodide-lock.json").read_text(encoding="utf-8"))["packages"]
    wanted = ["shapely"]
    for name in wanted:
        entry = packages[name]
        (folder / entry["file_name"]).write_bytes(
            download(PACKAGES + entry["file_name"], entry["sha256"])
        )
        wanted += [d for d in entry["depends"] if d not in wanted]


def add_pcbsense(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(SOURCE.rglob("*.py")):
            archive.write(file, Path("pcbsense") / file.relative_to(SOURCE))


def build() -> None:
    if SITE.exists():
        shutil.rmtree(SITE)
    shutil.copytree(SOURCE / "app" / "web", SITE)
    page = (SITE / "index.html").read_text(encoding="utf-8")
    page = page.replace(
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{POLICY}">',
    )
    (SITE / "index.html").write_text(page, encoding="utf-8", newline="\n")
    text = (SITE / "demo.kicad_pcb").read_text(encoding="utf-8")
    answer = call(Session(), "open", {"name": "demo.kicad_pcb", "text": text})
    (SITE / "demo.json").write_text(json.dumps(answer), encoding="utf-8")
    add_pcbsense(SITE / "pcbsense.zip")
    add_python(SITE / "pyodide")
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file())
    print(f"Wrote {SITE}, {size / 1e6:.0f} MB")


if __name__ == "__main__":
    build()
