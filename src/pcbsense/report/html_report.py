"""A single HTML file: no scripts, no web fonts, nothing loaded from the internet."""

from __future__ import annotations

from collections import Counter
from html import escape

from pcbsense import __version__
from pcbsense.checks.decoupling import CHECK_NAME as CAPACITOR_CHECK
from pcbsense.checks.power import CHECK_NAME as POWER_CHECK
from pcbsense.checks.power_text import current, drop_range
from pcbsense.config import Config
from pcbsense.model import Board, CheckResult, CheckStatus, Finding
from pcbsense.nets import display_name
from pcbsense.report.checklist import Section, build_checklist
from pcbsense.report.drawing import BoardDrawing

STYLE = """
:root{color-scheme:light dark;--bg:#fbfaf7;--ink:#22252a;--soft:#62676f;--line:#d9d6cd;
--board:#efece2;--ground:#a9cbb0;--power:#e3c58b;--slow:#b9b5a8;--fast:#1f5fa8;--gap:#c8261d;
--pad:#8d8875;--blocker:#8d8875;--high:#b3211a;--medium:#a85b00;--low:#55606e;--info:#1f5fa8}
@media(prefers-color-scheme:dark){:root{--bg:#17191c;--ink:#e6e4de;--soft:#a0a4aa;--line:#363a40;
--board:#24272b;--ground:#36593f;--power:#6b5423;--slow:#4d5157;--fast:#74aef0;--gap:#ff6a5e;
--pad:#8f8b7c;--blocker:#8f8b7c;--high:#ff8379;--medium:#f0a64e;--low:#a9b4c2;--info:#74aef0}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,"Segoe UI",sans-serif}
main{max-width:58rem;margin:0 auto;padding:2.5rem 1.25rem 4rem}
h1{font-size:1.7rem;line-height:1.2;margin:0 0 .3rem;overflow-wrap:anywhere}
h2{font-size:1.25rem;margin:2.8rem 0 .8rem;padding-top:1rem;border-top:2px solid var(--ink)}
h3{font-size:1.08rem;margin:0 0 .3rem;overflow-wrap:anywhere}
p{margin:.4rem 0;max-width:44rem}
.soft,figcaption{color:var(--soft);font-size:.9rem}
.verdict{font-size:1.1rem;margin:1.2rem 0}
.notice{border:1px solid var(--medium);padding:.7rem 1rem;margin:1rem 0}
article{padding:1.6rem 0;border-bottom:1px solid var(--line)}
article:target h3{text-decoration:underline}
.sev{font-weight:650}.high{color:var(--high)}.medium{color:var(--medium)}
.low{color:var(--low)}.info{color:var(--info)}
dl{display:grid;grid-template-columns:7.5rem 1fr;gap:.45rem 1rem;margin:1rem 0 0}
dt{font-weight:600}dd{margin:0;max-width:40rem;overflow-wrap:anywhere}
@media(max-width:36rem){dl{grid-template-columns:1fr;gap:.1rem}dd{margin-bottom:.6rem}}
figure{margin:1rem 0}
svg{display:block;width:100%;height:auto;border:1px solid var(--line)}
svg.overview{max-height:80vh}svg.zoom{max-width:36rem}
.table{overflow-x:auto}table{border-collapse:collapse;font-size:.92rem}
th,td{text-align:left;padding:.3rem 1.2rem .3rem 0;border-bottom:1px solid var(--line)}
.checks{list-style:none;padding:0;max-width:46rem}
.checks li{margin:.55rem 0}
.checks label{display:grid;align-items:start;grid-template-columns:1.6rem 1fr}
.checks input{margin:.35rem 0 0;justify-self:start}
.key{display:inline-block;width:.85em;height:.85em;margin:0 .3em 0 .8em;vertical-align:-.08em}
.key:first-child{margin-left:0}
@media print{h2{break-after:avoid}article,figure{break-inside:avoid}}
"""

SVG_STYLE = """
svg path{stroke-linecap:round;stroke-linejoin:round}
.board{fill:var(--board)}.ground{fill:var(--ground)}.power{fill:var(--power)}
.blocker,.pad{fill:var(--pad)}.pads{fill:var(--slow)}
.slow,.fast,.gap,.note,.scale{fill:none}
.slow{stroke:var(--slow)}.fast,.note{stroke:var(--fast)}.gap{stroke:var(--gap)}
.scale{stroke:var(--ink)}.scale-text{fill:var(--ink);font-family:system-ui,sans-serif}
.mark{fill:var(--bg);stroke:currentColor}
.mark-text{fill:var(--ink);text-anchor:middle;font-family:system-ui,sans-serif;font-weight:600}
"""


def _key(*items: tuple[str, str]) -> str:
    return "".join(
        f'<span class="key" style="background:var(--{colour})"></span>{escape(label)}'
        for colour, label in items
    )


GAP_WORDS = {
    "PWR-WIDTH": "too thin", "PWR-DROP": "where most voltage is lost",
    "CAP-FAR": "way to the capacitor",
}
PASSED = {
    POWER_CHECK: "The supply tracks that were checked are wide enough.",
    CAPACITOR_CHECK: "Every supply pin that was checked has a capacitor close by.",
}


def _verdict(results: list[CheckResult]) -> str:
    findings = [f for r in results for f in r.findings]
    if all(r.status is CheckStatus.NOT_CHECKED for r in results):
        return "Nothing could be checked on this board. The reason is below."
    if not findings:
        text = " ".join(
            PASSED.get(r.name, "No ground gaps found under the fast nets that were checked.")
            for r in results if r.checked_nets or r.loads
            or (r.name == CAPACITOR_CHECK and r.status is not CheckStatus.NOT_CHECKED)
        ) or "Nothing was found."
        if any(r.status is not CheckStatus.CHECKED for r in results):
            text += " Not everything was checked, see below."
        return text
    counts = Counter(f.severity.value for f in findings)
    words = [f"{counts[s]} {s}" for s in ("high", "medium", "low") if counts[s]]
    if counts["info"]:
        words.append(f"{counts['info']} for information")
    total = len(findings)
    return f"{total} finding{'s' if total != 1 else ''}: {', '.join(words)}."


def _finding(number: int, finding: Finding, drawing: BoardDrawing, board: Board) -> str:
    place = finding.layer
    if finding.x is not None and finding.y is not None:
        x, y = board.shown(finding.x, finding.y)
        place += f", x {x:.2f} mm, y {y:.2f} mm"
    nets = ", ".join(display_name(n) for n in (finding.net, *finding.related_nets))
    zoom = drawing.zoom(finding)
    references = " and ".join(finding.reference_layers)
    figure = ""
    if zoom:
        power = finding.rule_id.startswith(("PWR", "CAP"))
        keys = []
        if references or 'class="ground"' in zoom:
            keys.append(("ground", f"ground copper on {references or finding.layer}"))
        if 'class="power"' in zoom:
            keys.append(("power", "power copper"))
        keys += [("fast", nets if power else "fast track"), ("pad", "pads and other copper")]
        if finding.severity != "info":
            keys.append(("gap", GAP_WORDS.get(finding.rule_id, "no plane under it")))
        figure = f"<figure>{zoom}<figcaption>{_key(*keys)}</figcaption></figure>"
    rows = [
        ("What", finding.what),
        ("Why", finding.why),
        ("Fix", finding.fix),
        ("Bench test", finding.bench_test),
        ("Measured", finding.measured),
        ("Limit", finding.limit),
        ("Nets", nets),
        ("Where", place),
    ]
    table = "".join(f"<dt>{name}</dt><dd>{escape(text)}</dd>" for name, text in rows)
    return (
        f'<article id="finding-{number}"><h3>{number}. {escape(finding.title)}</h3>'
        f'<p class="soft"><span class="sev {finding.severity}">{finding.severity.capitalize()}'
        f"</span> severity, {finding.confidence} confidence, rule {finding.rule_id}</p>"
        f"{figure}<dl>{table}</dl></article>"
    )


def _checklist(sections: list[Section]) -> str:
    blocks = []
    for section in sections:
        items = "".join(
            f'<li><label><input type="checkbox"><span>{escape(item)}</span></label></li>'
            for item in section.items
        )
        blocks.append(f'<h3>{escape(section.title)}</h3><ul class="checks">{items}</ul>')
    return "".join(blocks)


def _nets_table(result: CheckResult) -> str:
    if not result.checked_nets:
        return ""
    rows = "".join(
        f"<tr><td>{escape(display_name(net.name))}</td><td>{net.confidence}</td>"
        f"<td>{escape(net.reason)}</td></tr>"
        for net in result.checked_nets
    )
    return (
        f"<details><summary>{len(result.checked_nets)} net(s) were treated as fast</summary>"
        '<div class="table"><table><tr><th>Net</th><th>Confidence</th><th>Reason</th></tr>'
        f"{rows}</table></div></details>"
    )


def _loads_table(result: CheckResult) -> str:
    if not result.loads:
        return ""
    rows = ""
    for load in result.loads:
        share = ""
        if load.volts:
            low, high = (100 * drop / load.volts for drop in (load.drop_low, load.drop_high))
            share = f"{low:.1f} to {high:.1f} % of {load.volts:g} V"
        rows += (
            f"<tr><td>{escape(display_name(load.net))}</td><td>{escape(load.source)}</td>"
            f"<td>{escape(load.part)}</td><td>{current(load.amps)}</td>"
            f"<td>{drop_range(load.drop_low, load.drop_high)}</td><td>{share}</td></tr>"
        )
    return (
        '<div class="table"><table><tr><th>Net</th><th>From</th><th>To</th><th>Current</th>'
        f"<th>Voltage lost</th><th>Share</th></tr>{rows}</table></div>"
    )


def to_html(board: Board, results: list[CheckResult], config: Config) -> str:
    findings = [f for result in results for f in result.findings]
    fast = {net.name for result in results for net in result.checked_nets}
    drawing = BoardDrawing(board, config, fast)

    warnings = "".join(f'<p class="notice">{escape(w)}</p>' for w in board.warnings)
    status = ""
    for result in results:
        if result.name == POWER_CHECK and not config.power.rails:
            # Nothing is wrong. The user has just not told it the currents.
            status += (
                f'<p class="soft">{escape(result.name)}: {result.status}. No currents were '
                "given (see [power] in the settings).</p>"
            )
            continue
        muted = f" {result.muted} muted finding(s) are not shown." if result.muted else ""
        notes = "".join(f"<p>{escape(note)}</p>" for note in result.notes)
        css = "" if result.status is CheckStatus.CHECKED and not notes else ' class="notice"'
        status += (
            f"<div{css}><p><strong>{escape(result.name)}: {result.status}.</strong> "
            f"{escape(result.summary)}{muted}</p>{notes}</div>{_nets_table(result)}{_loads_table(result)}"
        )
    details = "".join(_finding(i, f, drawing, board) for i, f in enumerate(findings, 1))
    overview = drawing.overview(findings)
    if overview:
        keys = [("slow", "pads and tracks"), ("fast", "fast tracks")]
        if any(f.rule_id == "GND-GAP" for f in findings):
            keys.append(("gap", "no plane under it"))
        if any(f.rule_id.startswith("PWR") for f in findings):
            keys.append(("gap", "supply track with a problem"))
        if any(f.rule_id == "CAP-FAR" for f in findings):
            keys.append(("gap", GAP_WORDS["CAP-FAR"]))
        overview = f"<figure>{overview}<figcaption>{_key(*keys)}</figcaption></figure>"
    findings_block = f"<h2>Findings</h2>{details}" if details else ""
    layers = len(board.copper_layers)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PCBSense report: {escape(board.path.name)}</title>
<style>{STYLE}{SVG_STYLE}</style>
</head>
<body><main>
<h1>{escape(board.path.name)}</h1>
<p class="soft">{layers} copper layer{"s" if layers != 1 else ""}, {len(board.nets)} nets,
{len(board.tracks)} track pieces, {len(board.vias)} vias. Checked by PCBSense {__version__}.</p>
<p class="verdict">{escape(_verdict(results))}</p>
{warnings}{status}
{overview}
{findings_block}
<h2>Bring-up checklist</h2>
<p class="soft">For the first time you power this board. Ticks are not saved, so print the page
or keep the tab open.</p>
{_checklist(build_checklist(board, results, config))}
<h2>What this report does not cover</h2>
<p>PCBSense is an early warning, not a sign-off. It looks for gaps in the plane under fast
tracks, and for supply pins without a capacitor close by. If you give the currents, it also checks
the width of supply tracks and the voltage lost in them. It does not check the loss on the ground
side, the current in vias, the way from a capacitor to ground, how much capacitance a chip needs,
the heat of the parts, impedance, or whether the circuit works. Run the DRC of your board program
as well.</p>
</main></body>
</html>
"""
