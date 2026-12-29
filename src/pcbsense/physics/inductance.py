"""How much a track slows down a sudden change of current."""

from __future__ import annotations

import math


def track_inductance_nh_per_mm(width_mm: float, height_mm: float) -> float:
    """Inductance of a track above ground copper: 0.2 * ln(8h/w + w/(4h)) nH per mm.

    `height` is the distance to the ground copper below. It is the impedance of a microstrip
    in air, 60 * ln(8h/w + w/(4h)) ohm, divided by the speed of light.

    Source: E. Hammerstad and O. Jensen, Accurate Models for Microstrip Computer-Aided Design
    (1980); the short form is found in most textbooks, e.g. Pozar, Microwave Engineering.
    Valid for: a track not wider than its height above solid ground, and thin copper. For a
    wider track it reads too high by a few percent.
    """
    if width_mm <= 0 or height_mm <= 0:
        raise ValueError("width and height must be above 0")
    return 0.2 * math.log(8 * height_mm / width_mm + width_mm / (4 * height_mm))


def voltage_dip_v(inductance_nh: float, amps: float, nanoseconds: float) -> float:
    """What an inductance takes away while the current changes: L * dI / dt.

    Source: the definition of inductance.
    Valid for: a current that changes evenly over this time.
    """
    if inductance_nh < 0 or nanoseconds <= 0:
        raise ValueError("the inductance cannot be negative, and the time must be above 0")
    return inductance_nh * amps / nanoseconds
