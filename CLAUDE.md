# PCBSense

An open-source PCB reviewer that teaches. It opens a finished KiCad board, finds
layout mistakes that a normal DRC misses, and for each one says what is wrong, why
it matters, how to fix it, and how to test it on the bench.

Users: students, hobbyists and small teams. It is an early-warning tool, not sign-off.

## Status

**Version 1 is built (25 December 2026).** Milestones 1 to 5 are done: parser, ground-gap check,
reports, validation on 13 KiCad demo boards, README and CI.

**Interactive page (29 December 2026).** `pcbsense open` serves it locally, and `scripts/build_page.py` builds the same
page for GitHub Pages with Python in the browser (Pyodide, copied into the site). It draws the return current, tries
repairs on a copy of the board (`app/whatif.py`), and re-checks when KiCad saves. The board file is never written.

**Power check (29 December 2026, version 2 part 1).** Track width (IPC-2221) and voltage drop, from currents the user
gives per part (`[power.rails]` or the Currents tab). `network.py` solves the copper of a net as resistors. Without
currents it says "not checked".

**Capacitor check (29 December 2026, version 2 part 2).** `checks/decoupling.py` follows the copper from every supply pin
to the nearest useful capacitor (`paths.py`, Dijkstra) and compares it with 6 mm of track. Pin kinds come from the
schematic. Without them it says "not checked". 21 findings on the 13 boards, see `docs/validation.md`.

**3D view (29 December 2026).** `app/web/solid.js` draws the board with WebGL 2 and no library, `camera.js` has the maths
(tested with Node). Layers can be pulled apart, and the return current is shown on its own layer. Part heights are sketched.

**Gerber input (29 December 2026).** A zip or folder with Gerber, drill and IPC-D-356 files becomes the same `Board`
(`parser/fabrication.py`). The files hold no parts, so there is no capacitor check. Copper without a name is never taken
for ground: the page or `[gerber.names]` asks. 13 KiCad demo boards give the same ground gaps both ways, see
`docs/validation.md`.

Next, one at a time, each after Hitesh's go-ahead: part limits entered by the user, heat
estimate. Independent boards for validation are still missing.

The parser is our own: kiutils 1.4.8 and kicadfiles 1.0.5 both crash on KiCad 10 files.

The project started from two planning reports, kept on the local machine and not in git:

- `PCBSense_5_Major_Problems.docx`: physics and detection ideas
- `PCBSense_Differentiators_Report.pdf`: product ideas

Treat them as background. Where they disagree with this file, this file wins.
They contain known errors (see "Errors in the reports").

## Scope

**Version 1 (build this):**

1. Read a `.kicad_pcb` file.
2. Find fast signals that cross a gap in their ground reference plane.
3. Report each finding with its location, reason, fix and bench test.
4. Export a board bring-up checklist based on the findings.

**Version 2:** trace width / IR drop, decoupling distance.
**Version 3:** thermal estimate, Gerber input (done), KiCad plugin.

**Not now:** accounts, cloud upload, payments, component database, failure-learning,
fab referrals, automatic layout edits. Do not add these or scaffold for them.

## Rules

- Runs fully offline. Never upload a board or send telemetry.
- Pass/fail comes from deterministic code. No LLM calls in version 1.
- Few false alarms matter more than many findings. If the data is missing, report
  "not checked" and say what is needed. Do not guess.
- Every finding has a confidence: high, medium or low. Every rule can be muted.
- Show estimates as ranges, not falsely exact numbers.
- Every formula has a unit test against a hand-worked value, with its source and
  valid range in the docstring.
- Never invent test results, board errata or accuracy claims.

## Tech

- Python 3.11+ (current shapely needs it), `src/` layout, `pytest`, `ruff`, type hints.
- `shapely` for geometry. Keep other dependencies few.
- Parsing: read the S-expression file directly, so KiCad need not be installed.
  Check whether a maintained parser supports current KiCad files before writing one.
- Interface: command line first, e.g.
  `pcbsense check board.kicad_pcb --config pcbsense.toml --out report.html`
- Output: a self-contained HTML report with an SVG board view, plus JSON.
- Development machine is Windows. Use `pathlib`, UTF-8, and no Unix-only commands.

Suggested layout:

```
src/pcbsense/
  model.py       Board, Net, Track, Via, Zone, Footprint, Stackup, Finding
  parser/        .kicad_pcb or Gerber files -> model
  physics/       pure formulas, no board knowledge
  checks/        one file per check: Board + Config -> list[Finding]
  report/        HTML, JSON, checklist
  cli.py
tests/
  boards/        small hand-made boards with known answers
```

## KiCad notes (confirm against real files)

- Units are mm and Y points down.
- The net syntax differs between KiCad versions (number plus name, or name only).
  Support both.
- Use a zone's `filled_polygon` data, not its outline. If zones are unfilled, stop
  that check and tell the user to refill zones and save.
- Handle track arcs, vias, multiple zones per net, and footprint rotation.

## Ground-gap check (first check)

1. Fast nets come from the config file first, then from net names (USB, CLK, ETH,
   HDMI, DDR, differential pairs). A name-only match has at most medium confidence.
2. Ground nets come from config, then names such as GND, AGND, DGND, VSS.
3. For each fast track, find the adjacent copper layer that acts as its reference.
4. Subtract the ground fill from the track path. What is left is uncovered length.
5. Ignore small gaps from via and pad clearances, and the short run at a pad.
   Keep these thresholds in config and document why each default was chosen.
6. A track over a solid power plane is an info note, not a failure.
7. If no ground plane exists at all, give one board-level finding, not hundreds.

Test boards needed at minimum: solid plane (0 findings), slot under a track (1),
slot beside a track (0), via clearance only (0), unfilled zone (not checked), no plane (1).

## Finding format

Each finding has: rule id, severity, confidence, net, layer, x/y in mm, measured value,
limit, **what**, **why**, **fix**, **bench test**.

Write for a second-year ECE student: short sentences, and explain a term on first use.
Say "move the track or fill the slot". Do not claim an exact component move is safe
unless the code checked for collisions.

## Errors in the reports (do not copy)

| Report says | Correct |
|---|---|
| 2 A needs 43 mil | About 30.8 mil (external, 1 oz, 10 °C rise). 42.4 is the area in mil²; the ÷1.378 was skipped |
| Widening a trace raises impedance | Widening lowers it |
| 0.3 mm via = 58.8 °C/W | Only if solid copper. With 25 µm plating, 1.6 mm board: about 192 °C/W |
| 16 vias bring a 3 W QFN to 97 °C | Too optimistic. Copper area and airflow dominate |
| Warn if capacitor resonance < IC frequency | Drop it. 100 nF with 0.5 nH resonates near 22.5 MHz, so good boards fail |
| All CLK/SPI/UART must be 50 Ω | Only check impedance where the interface or user requires it |
| Trace length vs clock wavelength | Use signal rise time, not clock frequency |
| Trace current = chip Icc | Not true. Ask the user for current per power net |
| No affordable tool exists | Salitronic Gerber Analyzer and kisi (GPL-3.0) overlap |

Values for unit tests:

- IPC-2221, 2 A, 10 °C, 1 oz: 30.76 mil external (k = 0.048), about 80 mil internal (k = 0.024)
- 10 mil wide, 1 oz (35 µm), 1 inch long, 1.72e-8 Ω·m: 49.1 mΩ
- Microstrip W = 0.2032, H = 0.2, T = 0.035 mm, Er = 4.3, using the report formula: 65.6 Ω

## Milestones

1. **Foundation:** project setup, data model, parser, `pcbsense info board.kicad_pcb`
   printing layers, nets, tracks, vias and zones. Tests pass.
2. **Ground-gap check** with the test boards above.
3. **Report:** HTML with board view, JSON, and bring-up checklist.
4. **Real boards:** run on about 10 open-source KiCad boards. Record true findings and
   false alarms in `docs/validation.md`, with board source and licence.
5. **Release prep:** README, contributing guide, example report, CI.

Do one milestone at a time. At the end of each, run the tests, summarise what works
and what does not, and wait for the user before starting the next.

## Working with the user

- Hitesh is an ECE student building this with friends. Explain decisions simply.
- Commit locally in small steps. Ask before pushing, publishing, or creating a remote.
- **Licence: MIT** (decided 25 December 2026). Do not copy code from kisi or any other GPL
  project.
- Do not commit other people's boards unless their licence allows it.
- Leave the two report files unchanged.
