import pytest

from pcbsense.physics.power import (
    resistivity_ohm_m,
    temperature_rise_c,
    track_resistance_ohm,
    via_resistance_ohm,
    width_for_current_mm,
)

MIL = 0.0254
OZ = 0.03503  # 1.379 mil of copper


def test_width_of_an_outer_track():
    # By hand, 2 A and 10 °C: 0.048 * 10^0.44 = 0.048 * 2.7542 = 0.13220
    # 2 / 0.13220 = 15.128, and 15.128^(1 / 0.725) = 42.42 mil². 42.42 / 1.379 mil = 30.76 mil
    assert width_for_current_mm(2, 10, OZ) / MIL == pytest.approx(30.76, abs=0.05)


def test_width_of_an_inner_track():
    # Half the k gives 2^(1 / 0.725) = 2.601 times the area: 30.76 * 2.601 = 80.0 mil
    assert width_for_current_mm(2, 10, OZ, inner=True) / MIL == pytest.approx(80.0, abs=0.2)


def test_temperature_rise_is_the_same_formula_turned_round():
    assert temperature_rise_c(2, 30.76 * MIL, OZ) == pytest.approx(10, abs=0.02)
    # By hand: twice the current is 2^(1 / 0.44) = 4.832 times the rise
    assert temperature_rise_c(4, 30.76 * MIL, OZ) == pytest.approx(48.3, abs=0.2)


def test_track_resistance():
    # By hand: 1.72e-8 * 0.0254 / (0.000254 * 0.000035) = 0.04914 ohm
    assert track_resistance_ohm(25.4, 0.254, 0.035) == pytest.approx(0.0491, abs=0.0001)


def test_warm_copper_resists_more():
    # By hand: 1 + 0.00393 * 40 = 1.1572
    assert resistivity_ohm_m(60) / resistivity_ohm_m(20) == pytest.approx(1.1572)


def test_via_resistance():
    # By hand: area = pi * 0.425 * 0.025 = 0.03338 mm². 1.72e-5 * 1.6 / 0.03338 = 0.824 mohm
    assert via_resistance_ohm(1.6, 0.4, 0.025) == pytest.approx(0.000824, abs=1e-6)


@pytest.mark.parametrize("call", [
    lambda: width_for_current_mm(1, 0, OZ),
    lambda: width_for_current_mm(-1, 10, OZ),
    lambda: temperature_rise_c(1, 0, OZ),
    lambda: track_resistance_ohm(1, 1, 0),
    lambda: via_resistance_ohm(1, 0, 0.025),
])
def test_impossible_values_are_errors(call):
    with pytest.raises(ValueError):
        call()
