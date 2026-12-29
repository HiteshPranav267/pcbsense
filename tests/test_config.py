import pytest

from pcbsense.config import Config, ConfigError, load_config, parse_config


def test_defaults_without_a_file():
    assert load_config(None) == Config()


def test_reads_values(tmp_path):
    path = tmp_path / "pcbsense.toml"
    path.write_text(
        '[nets]\nfast = ["A*"]\nrise_time_ns = { "A1" = 2 }\n[ground_gap]\nmin_detour_mm = 5\n'
        '[rules]\nmute = ["GND-NONE"]\n', encoding="utf-8")
    config = load_config(path)
    assert config.nets.fast == ["A*"]
    assert config.nets.rise_time_ns == {"A1": 2}
    assert config.ground_gap.min_detour_mm == 5
    assert config.rules.mute == ["GND-NONE"]


@pytest.mark.parametrize(("data", "message"), [
    ({"net": {}}, "Unknown section"),
    ({"nets": {"fastt": []}}, "Unknown setting 'fastt'"),
    ({"nets": {"fast": "USB"}}, "a list of text"),
    ({"nets": {"rise_time_ns": {"A": 0}}}, "nanoseconds"),
    ({"nets": {"guess_fast_from_names": 1}}, "true or false"),
    ({"ground_gap": {"min_gap_mm": -1}}, "0 or more"),
    ({"ground_gap": {"min_gap_mm": True}}, "0 or more"),
    ({"nets": 3}, "must be a section"),
])
def test_mistakes_are_errors(data, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(data)


def test_unknown_rule(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[rules]\nmute = ["GND-GAPS"]', encoding="utf-8")
    with pytest.raises(ConfigError, match="Unknown rule"):
        load_config(path)


def test_example_settings_file_loads(board_path):
    example = board_path("x").parents[2] / "examples" / "pcbsense.toml"
    assert load_config(example) == Config()  # the example shows the defaults


@pytest.mark.parametrize("rail", [
    {"loads": {"U1": 1}}, {"source": "J1"}, {"source": "J1", "loads": {}},
    {"source": "J1", "loads": {"U1": 0}}, {"source": "J1", "loads": {"U1": "2 A"}},
    {"source": "J1", "loads": {"J1": 1}}, {"source": "J1", "loads": {"U1": 1}, "volts": -5},
    {"source": "J1", "loads": {"U1": 1}, "amps": 5}, "J1",
])
def test_a_rail_that_makes_no_sense_is_an_error(rail):
    with pytest.raises(ConfigError):
        parse_config({"power": {"rails": {"+5V": rail}}})


def test_the_power_example_can_be_used(board_path):
    config = load_config(board_path("x").parents[2] / "examples" / "demo-power.toml")
    assert config.power.rails["+5V"].loads == {"J2": 2.0, "U1": 0.5}
