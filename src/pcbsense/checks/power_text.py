"""Wording for the supply-track findings. Same rules as in ground_gap_text."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pcbsense.nets import display_name


@dataclass(frozen=True)
class Narrow:
    net: str
    layer: str
    length: float
    width: float
    needed: float
    amps: float
    rise: float
    max_rise: float
    thickness: float
    known: bool  # the board file says how thick the copper is
    inner: bool


@dataclass(frozen=True)
class Drop:
    net: str
    source: str
    part: str
    amps: float
    volts: float
    low: float
    high: float
    limit: float
    percent: float
    kind: str  # where most of it is lost: track, via or area
    layer: str
    width: float
    length: float
    share: float
    others: tuple[str, ...]
    known: bool


def join_names(names: Sequence[str]) -> str:
    shown = [display_name(name) for name in names[:4]]
    if len(names) > 4:
        return ", ".join(shown) + f" and {len(names) - 4} more"
    return " and ".join([", ".join(shown[:-1]), shown[-1]] if len(shown) > 1 else shown)


def current(amps: float) -> str:
    if amps >= 0.995:
        return f"{amps:.3g} A"
    return f"{amps * 1000:.3g} mA"


def millivolts(volts: float) -> str:
    mv = volts * 1000
    if mv < 1:
        return f"{mv:.1f}"
    # Two figures are enough for an estimate.
    return f"{round(mv, 1 - math.floor(math.log10(mv))):g}"


def drop_range(low: float, high: float) -> str:
    return f"{millivolts(low)} to {millivolts(high)} mV"


def _round_up(width: float) -> str:
    return f"{math.ceil(width * 20 - 1e-6) / 20:.2f}".rstrip("0").rstrip(".") + " mm"


def _warmer(rise: float) -> str:
    if rise > 100:
        return "more than 100 °C"
    return f"about {5 * round(rise / 5)} °C"


def _copper(thickness: float, known: bool) -> str:
    um = f"{thickness * 1000:.0f} µm"
    return f"{um} copper" if known else f"{um} copper (assumed, the board file does not say it)"


# ---------------------------------------------------------------- too thin
def width_title(n: Narrow) -> str:
    return f"{display_name(n.net)} is too thin for {current(n.amps)}"


def width_measured(n: Narrow) -> str:
    return (
        f"{n.width:g} mm wide where it carries {current(n.amps)}, "
        f"{n.length:.1f} mm of thin track, {_copper(n.thickness, n.known)}"
    )


def width_limit(n: Narrow) -> str:
    side = "an inner" if n.inner else "an outer"
    return (
        f"{_round_up(n.needed)} for a {n.max_rise:g} °C rise on {side} layer (IPC-2221)"
    )


def width_what(n: Narrow) -> str:
    return (
        f"About {current(n.amps)} flows through this part of {display_name(n.net)} on "
        f"{n.layer}. The track is {n.width:g} mm wide there. By the IPC-2221 formula, which "
        f"board designers use for this, it gets {_warmer(n.rise)} warmer than the board around "
        "it. Ground copper close by makes it less."
    )


def width_why(n: Narrow) -> str:
    words = (
        "Copper has a little resistance, so current turns some power into heat (I²R). A thin "
        "track has more resistance and less surface to lose the heat. Warm copper resists "
        "more, which makes it warmer still."
    )
    if n.inner:
        words += " On an inner layer the board material keeps the heat in."
    if n.rise >= 40:
        words += " This much heat ages the board, and in a fault the track can burn through."
    return words


def width_fix(n: Narrow) -> str:
    return (
        f"Make this part at least {_round_up(n.needed)} wide, or use a copper zone. "
        f"In KiCad, select the track, press E and change the width. Then run DRC, because a "
        "wider track comes closer to its neighbours."
    )


def width_test(n: Narrow) -> str:
    return (
        f"Let the board run at full load for ten minutes. Measure how warm this track gets, "
        "with a thermal camera or a thermocouple, and compare it with a cool corner of the "
        f"board. Expect {_warmer(n.rise)} difference or less. Do not touch it, it can be hot."
    )


# ---------------------------------------------------------------- too much voltage lost
def _where(d: Drop) -> str:
    if d.kind == "track":
        return f"{d.length:.0f} mm of {d.width:g} mm wide track on {d.layer}"
    return "vias" if d.kind == "via" else f"the copper zone on {d.layer}"


def drop_title(d: Drop) -> str:
    verb = "loses" if d.low > d.limit else "may lose"
    return f"{display_name(d.net)} {verb} too much voltage on the way to {d.part}"


def drop_measured(d: Drop) -> str:
    low, high = d.low / d.volts * 100, d.high / d.volts * 100
    return f"{drop_range(d.low, d.high)} lost, {low:.1f} to {high:.1f} % of {d.volts:g} V"


def drop_limit(d: Drop) -> str:
    return f"{millivolts(d.limit)} mV, which is {d.percent:g} % of {d.volts:g} V"


def drop_what(d: Drop) -> str:
    words = (
        f"On its way from {d.source} to {d.part}, {display_name(d.net)} loses about "
        f"{drop_range(d.low, d.high)}. {d.part} takes {current(d.amps)}. "
        + (f"Nearly all of it is lost in {_where(d)}." if d.share > 0.95
           else f"The biggest part ({d.share * 100:.0f} %) is lost in {_where(d)}.")
    )
    if d.others:
        words += f" {join_names(d.others)} also get{'s' if len(d.others) == 1 else ''} too little."
    if not d.known:
        words += " The copper thickness is assumed, because the board file does not say it."
    return words


def drop_why(d: Drop) -> str:
    return (
        "A track is a small resistor. By Ohm's law it takes voltage = current x resistance. "
        "What is lost on the way is missing at the chip. If the supply falls below the chip's "
        "minimum, it resets or behaves strangely, often only when a motor or radio switches on."
    )


def drop_fix(d: Drop) -> str:
    if d.kind == "track":
        # The rest of the way stays as it is, so this part has to make up for all of it.
        others = d.high * (1 - d.share)
        if others < 0.8 * d.limit:
            width = d.width * d.high * d.share / (d.limit - others)
            return (
                f"Make the {d.width:g} mm part about {_round_up(width)} wide, or use a copper "
                "zone. A shorter way helps just as much. Run DRC afterwards, because a wider "
                "track comes closer to its neighbours."
            )
        return (
            f"One wider track is not enough here. Use a copper zone from {d.source} to {d.part}, "
            "or move the two closer together."
        )
    if d.kind == "via":
        return "Put more vias side by side where the supply changes layers. They share the current."
    return "Make the zone wider at its narrowest place, or add a second one on another layer."


def drop_test(d: Drop) -> str:
    return (
        f"Set a multimeter to millivolts DC. While the board works at full load, hold one probe "
        f"on the {display_name(d.net)} pin of {d.source} and the other on the same net at "
        f"{d.part}. Expect about {drop_range(d.low, d.high)}. Then do the same between the two "
        "ground pins: that loss comes on top."
    )
