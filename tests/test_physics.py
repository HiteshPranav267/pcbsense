import pytest

from pcbsense.physics.signals import (
    critical_length_mm,
    knee_frequency_mhz,
    propagation_delay_ns_per_mm,
)


def test_propagation_delay():
    # By hand: sqrt(4) / 299.792 mm/ns = 2 / 299.792 = 0.0066713 ns/mm
    assert propagation_delay_ns_per_mm(4.0) == pytest.approx(0.0066713, rel=1e-4)


def test_critical_length():
    # By hand: a 1 ns edge at Er_eff = 4 is 1 / 0.0066713 = 149.9 mm long. A sixth is 24.98 mm.
    assert critical_length_mm(1.0, 4.0) == pytest.approx(24.98, abs=0.01)


def test_knee_frequency():
    # By hand: 0.5 / 1 ns = 500 MHz
    assert knee_frequency_mhz(1.0) == pytest.approx(500)


def test_impossible_values_are_errors():
    with pytest.raises(ValueError):
        propagation_delay_ns_per_mm(0.5)
    with pytest.raises(ValueError):
        critical_length_mm(0, 4)
    with pytest.raises(ValueError):
        knee_frequency_mhz(-1)
