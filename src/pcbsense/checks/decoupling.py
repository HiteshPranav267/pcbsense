"""Finds chips whose supply pins have no capacitor close by.

For each supply pin of each chip:

1. Collect the capacitors that sit between the pin's net and ground, with a useful value.
2. Follow the copper from the pin to the nearest one. The length of the track counts, not the
   distance through the air.
3. Compare it with the limit. Pins of one chip on one net become one finding.
"""

from __future__ import annotations

import re
from collections import defaultdict

import shapely

from pcbsense.checks import decoupling_text as text
from pcbsense.config import Config, DecouplingConfig
from pcbsense.geometry import lines_only
from pcbsense.model import (
    Board,
    CheckResult,
    CheckStatus,
    Confidence,
    Finding,
    Footprint,
    Pad,
    Severity,
)
from pcbsense.nets import display_name, is_ground, leaf
from pcbsense.paths import CopperWays, Way

CHECK_NAME = "Capacitors at supply pins"

OPEN_THE_DESIGN = (
    "Open the board itself to check this. KiCad is free and can import boards from several other "
    "programs, such as Altium, Eagle and EasyEDA (File > Import Non-KiCad Board File). Save it as "
    ".kicad_pcb and open that here."
)

# Connectors, batteries, switches and test points pass a supply on. They do not switch.
_NOT_A_CHIP = re.compile(r"^(?:J|P|CN|CON|USB|TP|H|SW|S|BT|BAT|F|FB|L|R|C|D|LED|#)\d")
_CHIP = re.compile(r"^(?:U|IC)\d")
_CAPACITOR = re.compile(r"^C\d")
# Only used if the symbol does not say what kind of pin it is.
_SUPPLY_NAME = re.compile(r"^(?:[ADP]?V(?:CC|DD|IN)(?:IO)?[A-Z0-9]?(?:_\w+)?|\d+V\d*)$")
_GROUND_NAME = re.compile(r"^(?:[ADEP]?GND|[ADP]?VSS|VEE)")
_ZERO_OHM = re.compile(r"(?:^|_)0+(?:\.0+)?\s*(?:R|Ω|OHMS?)?(?:_|$)", re.IGNORECASE)
_UNKNOWN_KIND = ("", "passive", "unspecified")

_VALUE = re.compile(
    r"(?<![A-Za-z0-9.,])(\d+(?:[.,]\d+)?)\s*([pnuµμ])(\d*)f?(?![a-z0-9])", re.IGNORECASE
)
_SIZE = {"p": 1e-3, "n": 1.0, "u": 1e3, "µ": 1e3, "μ": 1e3}


def capacitance_nf(value: str) -> float | None:
    """100n, 0.1uF, 4u7 and CC1206_100NF_50V are understood. None: not readable."""
    found = _VALUE.search(value)
    if not found:
        return None
    number, unit, decimals = found.groups()
    number = number.replace(",", ".")
    if decimals and "." in number:
        return None
    return float(f"{number}.{decimals}" if decimals else number) * _SIZE[unit.lower()]


def supply_pins(chip: Footprint, config: Config) -> tuple[list[Pad], Confidence]:
    """The chip's supply pins, and how sure we are that they are."""
    def usable(pad: Pad) -> bool:
        if not pad.net or pad.net.startswith("unconnected-(") or is_ground(pad.net, config.nets):
            return False
        # A pin named VSS is the chip's ground, unless the net is a negative supply such as -12V.
        return not _GROUND_NAME.match(pad.function.upper()) or leaf(pad.net).startswith("-")

    if _NOT_A_CHIP.match(chip.ref):
        return [], Confidence.LOW
    marked = [pad for pad in chip.pads if pad.kind.startswith("power_in")]
    if marked:
        return [pad for pad in marked if usable(pad)], Confidence.HIGH
    if not _CHIP.match(chip.ref):
        return [], Confidence.LOW
    named = [
        pad for pad in chip.pads if pad.kind in _UNKNOWN_KIND and usable(pad)
        and _SUPPLY_NAME.match(re.sub(r"[{}]", "", pad.function).replace("_", "", 1).upper())
    ]
    return named, Confidence.MEDIUM


def check_decoupling(board: Board, config: Config) -> CheckResult:
    settings = config.decoupling
    ignored = {ref.upper() for ref in settings.ignore}
    by_net: dict[str, list[tuple[Footprint, list[Pad], Confidence]]] = defaultdict(list)
    chips, count = set(), 0
    for chip in board.footprints:
        if not chip.fitted or chip.ref.upper() in ignored:
            continue
        pins, confidence = supply_pins(chip, config)
        for net in dict.fromkeys(pad.net for pad in pins):
            own = [pad for pad in pins if pad.net == net]
            by_net[net].append((chip, own, confidence))
            chips.add(chip.ref)
            count += len(own)
    if board.from_gerber:
        return CheckResult(
            CHECK_NAME, CheckStatus.NOT_CHECKED,
            "Gerber files show only copper. They do not say which part is a capacitor, or which "
            "pin takes power.",
            notes=[OPEN_THE_DESIGN],
        )
    if not by_net:
        return CheckResult(
            CHECK_NAME, CheckStatus.NOT_CHECKED,
            "The board file does not say which pins are supply pins.",
            notes=["KiCad writes it when the board comes from a schematic. In the PCB Editor, "
                   "use Tools > Update PCB from Schematic (F8), save, and check again."],
        )
    result = CheckResult(
        CHECK_NAME, CheckStatus.CHECKED,
        f"Checked {count} supply pin{'s' if count != 1 else ''} of {len(chips)} "
        f"chip{'s' if len(chips) != 1 else ''}.",
    )
    for net, users in by_net.items():
        _check_net(board, config, net, users, result)
    if result.notes:
        result.status = CheckStatus.PARTIAL
    return result


def _grounds(chip: Footprint) -> set[str]:
    """What this chip itself calls ground. On a battery board that can be a net like BAT-."""
    return {pad.net for pad in chip.pads if pad.net and _GROUND_NAME.match(pad.function.upper())}


def _zero_ohm(board: Board, net: str) -> Footprint | None:
    """A fitted 0 ohm resistor that joins this net to another one that is not ground."""
    return next((
        part for part in board.footprints
        if part.fitted and re.match(r"^R\d", part.ref) and _ZERO_OHM.search(part.value)
        and net in {pad.net for pad in part.pads} and len({pad.net for pad in part.pads}) > 1
    ), None)


def _capacitors(
    board: Board, net: str, chip: Footprint, config: Config
) -> tuple[dict[str, Footprint], list[Footprint]]:
    """Fitted capacitors from this net to ground: those with a useful value, and the others."""
    grounds = _grounds(chip)
    settings: DecouplingConfig = config.decoupling
    good, other = {}, []
    for part in board.footprints:
        nets = {pad.net for pad in part.pads if pad.net}
        if not _CAPACITOR.match(part.ref) or not part.fitted or net not in nets:
            continue
        if not any(is_ground(n, config.nets) or n in grounds for n in nets - {net}):
            continue
        size = capacitance_nf(part.value)
        # A value that cannot be read gets the benefit of the doubt.
        if size is None or settings.min_nf * 0.99 <= size <= settings.max_uf * 1010:
            good[part.ref] = part
        else:
            other.append(part)
    return good, other


def _check_net(
    board: Board, config: Config, net: str,
    users: list[tuple[Footprint, list[Pad], Confidence]], result: CheckResult,
) -> None:
    joined = []
    for chip, pins, confidence in users:
        good, other = _capacitors(board, net, chip, config)
        link = _zero_ohm(board, net)
        if good:
            joined.append((chip, pins, confidence, good))
        elif link is not None:
            result.notes.append(
                f"{chip.ref} was not checked on {display_name(net)}. Its supply comes through "
                f"{link.ref} (0 ohm), and PCBSense does not follow the copper through a part."
            )
        else:
            result.findings.append(_none_finding(chip, pins, confidence, net, other, config))
    if not joined:
        return
    zones = [z for z in board.zones if z.net == net and z.fill_enabled and not z.is_teardrop]
    if zones and not any(z.fills for z in zones):
        result.notes.append(
            f"{display_name(net)} was not checked, because its zones are not filled. In KiCad, "
            "press B to refill all zones, save, and check again."
        )
        return
    ways = CopperWays(board, net, config.decoupling.zone_factor)
    pads = [pad for pad, _ in ways._pads]
    for chip, pins, confidence, good in joined:
        goals = {ways.joint(i): pad for i, pad in enumerate(pads) if pad.footprint in good}
        found = [
            (pad, ways.shortest(ways.joint(pads.index(pad)), set(goals)))
            for pad in pins if pad in pads
        ]
        if any(way is None for _, way in found):
            result.notes.append(
                f"{chip.ref} was not checked on {display_name(net)}, because copper does not join "
                "every supply pin to a capacitor. Finish the tracks or refill the zones."
            )
            continue
        limit = config.decoupling.max_track_mm
        far = [(pad, way) for pad, way in found if way.counted > limit]
        if confidence is not Confidence.HIGH and len(far) < len(found):
            continue  # one of the pins that look like supply pins is fine: do not guess
        if far:
            pad, way = max(far, key=lambda item: item[1].counted)
            result.findings.append(_far_finding(
                chip, pad, way, good[goals[way.end].footprint], len(far), confidence, config
            ))


def _none_finding(
    chip: Footprint, pins: list[Pad], confidence: Confidence, net: str,
    other: list[Footprint], config: Config,
) -> Finding:
    pad = pins[0]
    facts = text.Missing(
        chip.ref, chip.value, net, pad.number, pad.function, len(pins),
        tuple((part.ref, part.value) for part in other), config.decoupling.min_nf,
        config.decoupling.max_uf,
    )
    return Finding(
        rule_id="CAP-NONE", title=text.none_title(facts),
        severity=Severity.MEDIUM if other else Severity.HIGH, confidence=confidence,
        net=net, layer=pad.layers[0] if pad.layers else chip.layer,
        x=round(pad.at[0], 3), y=round(pad.at[1], 3),
        measured=text.none_measured(facts), limit=text.none_limit(facts),
        what=text.none_what(facts), why=text.why(), fix=text.none_fix(facts),
        bench_test=text.bench_test(chip.ref, net),
    )


def _far_finding(
    chip: Footprint, pad: Pad, way: Way, capacitor: Footprint, count: int,
    confidence: Confidence, config: Config,
) -> Finding:
    limit = config.decoupling.max_track_mm
    facts = text.Far(
        chip.ref, chip.value, pad.net, pad.number, pad.function, count, capacitor.ref,
        capacitor.value, way.track, way.area, limit, min(way.widths, default=0.25),
    )
    # A pin through the board is on every layer. Show the one with the most track.
    layer = max(pad.layers, key=lambda name: sum(
        line.length for where, line in way.lines if where == name))
    lines = [line for where, line in way.lines if where == layer]
    merged = lines_only(shapely.line_merge(shapely.union_all(lines))) if lines else []
    return Finding(
        rule_id="CAP-FAR", title=text.far_title(facts),
        severity=Severity.MEDIUM if way.counted > 2 * limit else Severity.LOW,
        confidence=confidence.lowered() if way.area > way.track else confidence,
        net=pad.net, layer=layer, x=round(pad.at[0], 3), y=round(pad.at[1], 3),
        measured=text.far_measured(facts), limit=text.far_limit(facts),
        what=text.far_what(facts), why=text.why(), fix=text.far_fix(facts),
        bench_test=text.bench_test(chip.ref, pad.net),
        gap_paths=[[(round(x, 4), round(y, 4)) for x, y in line.coords]
                   for line in sorted(merged, key=lambda line: -line.length)],
    )
