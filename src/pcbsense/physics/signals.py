"""Signal-speed formulas.

What makes a signal "fast" is how quickly it switches (its rise time), not its clock rate.
A 1 MHz clock with a 1 ns edge is a fast signal.
"""

from __future__ import annotations

import math

SPEED_OF_LIGHT_MM_PER_NS = 299.792458


def propagation_delay_ns_per_mm(epsilon_r_eff: float) -> float:
    """Time a signal needs to travel 1 mm: sqrt(Er_eff) / c.

    Er_eff is the effective relative permittivity the field sees. For FR-4 it is about 3
    for an outer-layer track and about 4 to 4.5 for an inner one.

    Source: Johnson and Graham, High-Speed Digital Design (1993), chapter 1.
    Valid for: Er_eff >= 1, low-loss lines (normal PCB tracks above a few MHz).
    """
    if epsilon_r_eff < 1:
        raise ValueError("Er_eff cannot be below 1 (vacuum)")
    return math.sqrt(epsilon_r_eff) / SPEED_OF_LIGHT_MM_PER_NS


def critical_length_mm(rise_time_ns: float, epsilon_r_eff: float) -> float:
    """Length below which a path is electrically short: one sixth of the edge length.

    The edge length is the distance the signal travels during its rise time. A path
    shorter than a sixth of that behaves roughly like a single lumped part.

    Source: Johnson and Graham, High-Speed Digital Design (1993), section 1.3.
    Valid for: digital edges. It is a rule of thumb, not a hard limit.
    """
    if rise_time_ns <= 0:
        raise ValueError("rise time must be above 0")
    return rise_time_ns / propagation_delay_ns_per_mm(epsilon_r_eff) / 6


def knee_frequency_mhz(rise_time_ns: float) -> float:
    """Frequency that holds most of a digital edge's energy: 0.5 / rise time.

    Source: Johnson and Graham, High-Speed Digital Design (1993), section 1.1.
    Valid for: 10 to 90 % rise time of a digital edge.
    """
    if rise_time_ns <= 0:
        raise ValueError("rise time must be above 0")
    return 0.5 / rise_time_ns * 1000
