"""Wording for the ground-gap findings.

Written for a second-year ECE student: short sentences, terms explained on first use.
Kept apart from the check so the words can improve without touching the logic.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcbsense.config import Config, GroundGapConfig
from pcbsense.model import Board
from pcbsense.nets import display_name, is_ground
from pcbsense.parser.fabrication import largest_unnamed
from pcbsense.physics.signals import knee_frequency_mhz


@dataclass(frozen=True)
class Cause:
    kind: str  # track, barrels, split or empty
    nets: tuple[str, ...] = ()
    count: int = 0


def name_list(names: list[str] | tuple[str, ...], most: int = 3) -> str:
    shown = ", ".join(display_name(name) for name in names[:most])
    extra = len(names) - most
    return f"{shown} and {extra} more" if extra > 0 else shown


def name_it(board: Board, what: str, config: Config) -> str:
    """How to give names to the copper of Gerber files, with a place that is on this board."""
    largest = largest_unnamed(board)
    place = largest[1] if largest else "B.Cu 12.5 30.1"
    if what == "ground" or not any(is_ground(net, config.nets) for net in board.nets):
        first = (
            "Say which copper is ground. On the page of pcbsense open, tap it. In a settings "
            f'file, give a place on it: [gerber.names] GND = ["{place}"].'
        )
        if largest:
            first += (
                f" That place is on the largest area, {largest[2]:.0f} mm² on {place.split()[0]}. "
                "It is often ground, but look at your board to be sure."
            )
    else:
        first = (
            "Name the fast tracks in the same way as ground, for example "
            '[gerber.names] USB_DP = ["F.Cu 10.5 20.25"].'
        )
    return first + (
        " Or export again with names: choose Gerber X2, or add an IPC-D-356 netlist to the files."
    )


COPLANAR_NOTE = (
    " Ground copper beside the track on the same layer carries part of the return current, so "
    "this one is probably less serious."
)


def gap_title(nets: list[str], cause: Cause) -> str:
    reason = {
        "track": "a slot cut by another track",
        "barrels": "a row of pad or via clearances",
        "split": "the split between two planes",
        "empty": "an area without ground copper",
    }[cause.kind]
    return f"{name_list(nets, 2)} cross{'es' if len(nets) == 1 else ''} {reason}"


def _detour_words(detour: float, is_minimum: bool) -> str:
    return f"{detour:.0f} mm or more" if is_minimum else f"roughly {detour:.0f} mm"


def gap_measured(length: float, detour: float, is_minimum: bool) -> str:
    return (
        f"{length:.1f} mm of track without a plane, "
        f"return path detour {_detour_words(detour, is_minimum)}"
    )


def gap_limit(settings: GroundGapConfig) -> str:
    return (
        f"detour under {settings.min_detour_mm:g} mm "
        f"and uncovered run under {settings.long_run_mm:g} mm"
    )


def gap_what(nets: list[str], layer: str, reference: str, length: float, cause: Cause) -> str:
    verb, them, track = (
        ("runs", "it", "the track") if len(nets) == 1 else ("run", "them", "track")
    )
    text = (
        f"{name_list(nets)} {verb} on {layer}. The plane that should be under {them} is on "
        f"{reference}, but it has a gap here. {length:.1f} mm of {track} has nothing "
        "solid beneath."
    )
    if cause.kind == "track":
        text += (
            " The gap is there because of tracks routed through the plane: "
            f"{name_list(cause.nets)}."
        )
    elif cause.kind == "barrels":
        text += (
            f" There are {cause.count} pads or vias in the gap. The clearance holes around "
            "them have joined into one long slot."
        )
    elif cause.kind == "split":
        text += " This is the border between a ground area and a power area."
    return text


def gap_why(
    detour: float,
    is_minimum: bool,
    coplanar: bool,
    rise_time: float | None,
    short_limits: tuple[float, float] | None,
) -> str:
    text = (
        "Every signal current needs a way back to its source. For a fast signal, that return "
        "current flows in the plane directly under the track. At a gap it has to go around, "
        f"here {_detour_words(detour, is_minimum)} further. The bigger loop has more "
        "inductance, so the edge can ring, neighbouring signals pick up more noise, and the "
        "board radiates more."
    )
    if coplanar:
        text += COPLANAR_NOTE
    if rise_time is not None and short_limits is not None:
        text += (
            f" With your {rise_time:g} ns rise time, paths shorter than about "
            f"{short_limits[0]:.0f} to {short_limits[1]:.0f} mm have little effect on the "
            "signal shape. Radiated noise can still increase."
        )
    return text


def gap_fix(cause: Cause, reference: str, layer_count: int) -> str:
    if cause.kind == "track":
        text = (
            f"Move {name_list(cause.nets)} off {reference} here, or make it much shorter, so "
            "the plane can fill in. If it must stay, move the fast track so it does not cross "
            "it."
        )
        if layer_count == 2:
            text += (
                " On a 2-layer board you can also give the current a short bridge: ground vias "
                "on both sides of the crossing, joined by ground copper on the fast track's "
                "own layer."
            )
        return text
    if cause.kind == "barrels":
        return (
            "Reduce the zone clearance around these pads or vias, or space them out, so "
            "copper can flow between them. Otherwise route the fast track around the row. "
            "Check your PCB maker's minimum clearance first."
        )
    if cause.kind == "split":
        return (
            "Move the track so it stays over one plane. If it must cross, place a 100 nF "
            "capacitor between the two planes next to the crossing, to give the return "
            "current a path."
        )
    return (
        "Move the track so it stays over solid ground, or fill the gap: extend the zone "
        f"outline on {reference}, or remove the cut-out. Then refill zones and run again."
    )


def gap_test(net: str, rise_time: float | None) -> str:
    bandwidth = ""
    if rise_time is not None:
        bandwidth = (
            f" For a {rise_time:g} ns edge, use a scope and probe good for at least "
            f"{knee_frequency_mhz(rise_time):.0f} MHz."
        )
    return (
        f"Probe {display_name(net)} at the receiving end with an oscilloscope. Use the short "
        "ground spring, not the long clip lead, because the clip adds ringing of its own. "
        "Look for overshoot and ringing after each edge. If you have a near-field probe, "
        "compare the noise over the gap with a spot where the plane is "
        f"solid.{bandwidth}"
    )


def no_plane_title(layers: tuple[str, ...], any_plane: bool) -> str:
    if any_plane:
        return f"Fast tracks on {', '.join(layers)} have no ground plane on another layer"
    return "The board has no ground plane for its fast signals"


def no_plane_measured(board: Board, planes, layers: tuple[str, ...], any_plane: bool) -> str:
    area = planes.copper.outline.area
    if not area:
        return "no ground copper area found"
    candidates = [la for la in board.copper_layers if not any_plane or la not in layers]
    shares = [(planes.ground(layer).area / area, layer) for layer in candidates]
    if not shares:
        return "the board has only one copper layer"
    share, layer = max(shares)
    return f"most ground copper is on {layer}: {share:.0%} of the board"


def no_plane_what(nets: list[str], layers: tuple[str, ...], any_plane: bool) -> str:
    where = "on any other layer" if any_plane else "on this board"
    return (
        f"{len(nets)} fast net(s) ({name_list(nets)}) are routed on {', '.join(layers)}, but "
        f"there is no large area of ground copper {where} for them to run over. A ground "
        "plane is a layer that is mostly solid copper connected to ground."
    )


NO_PLANE_WHY = (
    "Every signal current needs a way back to its source. Without a plane it returns through "
    "whatever ground tracks exist, which can make a large loop. A large loop radiates, picks "
    "up noise, and has an impedance (the ratio of voltage to current on the track) that "
    "changes along the way."
)


def no_plane_fix(board: Board) -> str:
    if len(board.copper_layers) == 1:
        return (
            "Run a ground track right beside each fast track, or move to a 2-layer board and "
            "use the second layer as ground."
        )
    return (
        "Add a ground zone that covers one whole layer next to the fast tracks, keep other "
        "tracks off that layer as much as you can, and join ground areas with vias. If this "
        "board is slow in practice, mute GND-NONE in the settings file."
    )


NO_PLANE_TEST = (
    "Probe a clock or data line at the receiving end with an oscilloscope and a short ground "
    "spring. Look for ringing after each edge. Then probe the ground of one chip against the "
    "ground at the power connector while the board runs. Spikes there mean the ground path "
    "is too long."
)


def power_what(nets: list[str], layer: str, reference: str) -> str:
    return (
        f"{name_list(nets)} on {layer}: part of the route has power copper under it on "
        f"{reference}, not ground."
    )


POWER_WHY = (
    "This is often fine. Return current can flow in a solid power plane. But where the signal "
    "starts or ends at ground, the current must pass between the planes through a decoupling "
    "capacitor (a capacitor between power and ground)."
)
POWER_FIX = (
    "Usually nothing. Check that there is a decoupling capacitor between this power plane and "
    "ground near both ends of the track."
)
POWER_TEST = (
    "If the signal shows ringing, probe the power rail near the chip with a short ground "
    "spring. Noise in step with the signal edges points to a missing decoupling capacitor."
)
