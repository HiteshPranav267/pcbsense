"""Wording for the capacitor findings. Same rules as in ground_gap_text."""

from __future__ import annotations

from dataclasses import dataclass

from pcbsense.nets import display_name
from pcbsense.physics.inductance import track_inductance_nh_per_mm, voltage_dip_v

# Ground copper is about 0.1 mm away on many 4-layer boards and 1.6 mm on 2-layer boards.
NEAR_GROUND_MM, FAR_GROUND_MM = 0.1, 1.6
# An example, not a claim about this chip: a small processor that starts to work.
STEP_AMPS, STEP_NS = 0.1, 2.0


@dataclass(frozen=True)
class Missing:
    chip: str
    value: str
    net: str
    pin: str
    function: str
    pins: int
    others: tuple[tuple[str, str], ...]  # capacitors with a value that does not help here
    min_nf: float
    max_uf: float


@dataclass(frozen=True)
class Far:
    chip: str
    value: str
    net: str
    pin: str
    function: str
    pins: int
    capacitor: str
    size: str
    track: float
    area: float
    limit: float
    width: float


def _chip(ref: str, value: str) -> str:
    return f"{ref} ({value})" if value and value != ref else ref


def _pin(number: str, function: str) -> str:
    function = function.removesuffix(f"_{number}")  # KiCad 10 writes VDD_14 for pin 14
    return f"pin {number} ({function})" if function else f"pin {number}"


def none_title(m: Missing) -> str:
    kind = "small " if m.others else ""
    return f"{m.chip} has no {kind}capacitor on {display_name(m.net)}"


def none_measured(m: Missing) -> str:
    if not m.others:
        return f"no capacitor from {display_name(m.net)} to ground on the whole board"
    names = ", ".join(f"{ref} ({value})" for ref, value in m.others[:3])
    return f"only {names}{' and others' if len(m.others) > 3 else ''} from this net to ground"


def none_limit(m: Missing) -> str:
    return f"a capacitor of {m.min_nf:g} nF to {m.max_uf:g} µF close to the pin"


def none_what(m: Missing) -> str:
    words = (
        f"{_chip(m.chip, m.value)} gets its supply from {display_name(m.net)} at "
        f"{_pin(m.pin, m.function)}"
        + (f" and {m.pins - 1} more" if m.pins > 1 else "") + ". "
    )
    if m.others:
        return words + (
            "There are capacitors on this net, but none with a value that helps against quick "
            f"changes: {none_measured(m)}."
        )
    return words + "No capacitor connects this net to ground."


def why() -> str:
    return (
        "A chip does not take its current evenly. Every time it switches, it needs a little more "
        "for a few nanoseconds. A track is too slow for that, because it has inductance: it "
        "resists a sudden change of current. A small capacitor next to the pin holds a reserve "
        "and delivers at once. Without it, the supply dips, and the chip can reset or make errors "
        "that come and go. This is called decoupling."
    )


def none_fix(m: Missing) -> str:
    return (
        f"Add a 100 nF ceramic capacitor between {display_name(m.net)} and ground, right next to "
        f"{_pin(m.pin, m.function)} of {m.chip}. The chip's datasheet says if it wants another "
        "value or a second one."
    )


def far_title(f: Far) -> str:
    return f"{f.chip}: the nearest capacitor on {display_name(f.net)} is far away"


def _way(f: Far) -> str:
    parts = [f"{f.track:.1f} mm of track"] if f.track >= 0.05 else []
    if f.area >= 0.05:
        parts.append(f"{f.area:.0f} mm through a copper area")
    return " and ".join(parts)


def far_measured(f: Far) -> str:
    return f"{_way(f)} from {_pin(f.pin, f.function)} to {f.capacitor}"


def far_limit(f: Far) -> str:
    return f"{f.limit:g} mm of track. A copper area counts much less"


def far_what(f: Far) -> str:
    low, high = (
        f.track * track_inductance_nh_per_mm(f.width, height)
        for height in (NEAR_GROUND_MM, FAR_GROUND_MM)
    )
    size = f" ({f.size})" if f.size else ""
    words = (
        f"The nearest useful capacitor for {_pin(f.pin, f.function)} of {_chip(f.chip, f.value)} "
        f"is {f.capacitor}{size}. The way to it is {_way(f)}. "
    )
    if f.pins > 1:
        words += f"{f.pins} supply pins of this chip are too far from one. "
    if f.track >= 1:
        dips = [voltage_dip_v(nh, STEP_AMPS, STEP_NS) for nh in (low, high)]
        words += (
            f"That track has roughly {low:.0f} to {high:.0f} nH of inductance. If a chip suddenly "
            f"needs 100 mA more within 2 ns, for example, its supply can dip by {dips[0]:.1f} to "
            f"{dips[1]:.1f} V."
        )
    return words


def far_fix(f: Far) -> str:
    return (
        f"Move {f.capacitor} next to {_pin(f.pin, f.function)}, or add a 100 nF capacitor there. "
        "Join pin and capacitor with a short, wide track, and give the capacitor its own via to "
        "ground. Check that nothing else is in the way."
    )


def bench_test(chip: str, net: str) -> str:
    return (
        f"Put an oscilloscope probe with a short ground spring on the {display_name(net)} pin of "
        f"{chip}. Set it to AC, 50 mV per division, and let the chip work hard. Look for dips and "
        "spikes. More than about 5 % of the supply is too much for many chips."
    )
