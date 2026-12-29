"""Formulas for copper that carries supply current: how warm it gets and what voltage it loses."""

from __future__ import annotations

import math

MM2_PER_MIL2 = 0.0254**2
K_OUTER, K_INNER = 0.048, 0.024  # IPC-2221: an inner track gives its heat away less easily
COPPER_OHM_M = 1.72e-8  # resistivity at 20 °C, soft copper
COPPER_PER_C = 0.00393  # it rises by this share for every °C


def width_for_current_mm(
    amps: float, rise_c: float, thickness_mm: float, inner: bool = False
) -> float:
    """Track width that warms up by `rise_c` when it carries `amps`.

    I = k * dT^0.44 * A^0.725, with the copper area A in square mil. Turned round:
    A = (I / (k * dT^0.44))^(1 / 0.725), and the width is A divided by the thickness.

    Source: IPC-2221, section 6.2. The formula is a fit to its charts.
    Valid for: up to 35 A, 10 to 100 °C rise, tracks up to 400 mil (10 mm) wide, 0.5 to 3 oz
    copper. It is for one long track without a plane close by. A plane makes it cooler.
    """
    if amps < 0 or rise_c <= 0 or thickness_mm <= 0:
        raise ValueError("the current cannot be negative, and the rest must be above 0")
    k = K_INNER if inner else K_OUTER
    area_mil2 = (amps / (k * rise_c**0.44)) ** (1 / 0.725)
    return area_mil2 * MM2_PER_MIL2 / thickness_mm


def temperature_rise_c(
    amps: float, width_mm: float, thickness_mm: float, inner: bool = False
) -> float:
    """How much warmer than the board around it a long track gets.

    The formula of `width_for_current_mm`, turned round for dT. Same source and same range:
    an answer below 10 or above 100 °C lies outside the charts and is only a rough guide.
    """
    if amps < 0 or width_mm <= 0 or thickness_mm <= 0:
        raise ValueError("the current cannot be negative, and the rest must be above 0")
    k = K_INNER if inner else K_OUTER
    area_mil2 = width_mm * thickness_mm / MM2_PER_MIL2
    return (amps / (k * area_mil2**0.725)) ** (1 / 0.44)


def resistivity_ohm_m(celsius: float) -> float:
    """Copper resistivity: rho20 * (1 + 0.00393 * (T - 20)).

    Source: IEC 60028 (annealed copper: 1.7241e-8 ohm metre and 0.00393 per °C at 20 °C).
    Valid for: about -50 to 150 °C, where the change is close to a straight line.
    """
    return COPPER_OHM_M * (1 + COPPER_PER_C * (celsius - 20))


def track_resistance_ohm(
    length_mm: float, width_mm: float, thickness_mm: float, celsius: float = 20
) -> float:
    """Resistance of a straight piece of copper: rho * length / (width * thickness).

    Source: the definition of resistivity.
    Valid for: direct current and low frequencies. Fast signals only use the copper's skin.
    """
    if length_mm < 0 or width_mm <= 0 or thickness_mm <= 0:
        raise ValueError("the length cannot be negative, and the rest must be above 0")
    return resistivity_ohm_m(celsius) * length_mm / (width_mm * thickness_mm) * 1000


def via_resistance_ohm(
    length_mm: float, hole_mm: float, plating_mm: float, celsius: float = 20
) -> float:
    """Resistance of a via: a copper tube around a hole.

    The copper area is pi * (hole + plating) * plating, for a finished hole diameter.

    Source: the definition of resistivity, and the area of a ring.
    Valid for: an empty via. Solder or filling only lowers the resistance.
    """
    if length_mm < 0 or hole_mm <= 0 or plating_mm <= 0:
        raise ValueError("the length cannot be negative, and the rest must be above 0")
    area = math.pi * (hole_mm + plating_mm) * plating_mm
    return resistivity_ohm_m(celsius) * length_mm / area * 1000
