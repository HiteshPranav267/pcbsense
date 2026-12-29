import pytest

from pcbsense.config import NetConfig
from pcbsense.model import Confidence
from pcbsense.nets import (
    find_fast_nets,
    is_ground,
    is_power,
    leaf,
    matches,
    rise_time_ns,
    volts_from_name,
)


def fast(*names: str, **settings) -> dict[str, Confidence]:
    found = find_fast_nets(names, NetConfig(**settings))
    return {name: net.confidence for name, net in found.items()}


@pytest.mark.parametrize(("net", "expected"), [
    ("/usb/D+", "D+"),
    ("GND", "GND"),
    ("Net-(U1-CLK)", "CLK"),
    ("Net-(U1-PA5{slash}SCK)", ""),  # a pin with several functions says nothing
    ("unconnected-(U1-CLK-Pad3)", ""),
    ("/~{RESET}", "RESET"),
])
def test_leaf(net, expected):
    assert leaf(net) == expected


@pytest.mark.parametrize("net", [
    "/USB_D+", "/usb/D-", "USB_DP", "/USB+", "/SPI_CLK", "MCLK", "/CLKLCA", "/8MHz_CLOCK",
    "SCK", "/SWCLK", "/RGMII_TXD0", "ETH_TX", "/HDMI_D0_P", "DDR_A3", "/VIDEO_CLK",
])
def test_names_that_look_fast(net):
    assert fast(net) == {net: Confidence.MEDIUM}


@pytest.mark.parametrize("net", [
    "/USB_VBUS", "/USB/LED1", "/USB_DET", "CLK_EN", "PCIE_CLKREQ", "/HDMI_HPD", "/HDMI_SCL",
    "/HDMI_5V", "/ETH_LED1", "/ETH_RST", "ETH_nLED_ACTIVITY", "/HDMI_PI.HOTPLUG", "GND",
    "DDR_VREF", "/BLOCK_A", "/CLKMOD0", "/RESET", "/SDA", "Net-(D1-K)", "+3V3",
])
def test_names_that_look_slow(net):
    assert fast(net) == {}


def test_differential_pairs_need_both_halves():
    assert fast("/TX_P", "/TX_N") == {"/TX_P": Confidence.LOW, "/TX_N": Confidence.LOW}
    assert fast("/TX_P") == {}


@pytest.mark.parametrize("pair", [("BAT+", "BAT-"), ("/VIN+", "/VIN-"), ("SPK_P", "SPK_N"),
                                  ("/ISENSE_P", "/ISENSE_N")])
def test_power_and_audio_pairs_are_not_fast(pair):
    assert fast(*pair) == {}


def test_settings_win_over_names():
    assert fast("/DATA7", "/CLK", fast=["DATA*"]) == {
        "/DATA7": Confidence.HIGH, "/CLK": Confidence.MEDIUM,
    }
    assert fast("/CLK", ignore=["/CLK"]) == {}
    assert fast("/CLK", guess_fast_from_names=False) == {}


@pytest.mark.parametrize("net", ["GND", "AGND", "DGND", "GNDA", "VSS", "/psu/PGND", "GND1"])
def test_ground(net):
    assert is_ground(net, NetConfig())


@pytest.mark.parametrize("net", ["GND_SENSE", "BAT-", "BACKGROUND", "+3V3"])
def test_not_ground(net):
    assert not is_ground(net, NetConfig())


@pytest.mark.parametrize("net", ["+3V3", "+5V", "3V3", "VCC", "VDD_IO", "+1.8V", "VBUS", "VBAT"])
def test_power(net):
    assert is_power(net, NetConfig())


@pytest.mark.parametrize("net", ["GND", "/USB_D+", "/SW", "/3D_PRINT", "VIDEO"])
def test_not_power(net):
    assert not is_power(net, NetConfig())


def test_patterns_ignore_case_and_sheet_names():
    assert matches("/usb/Data_P", ["DATA_*"])
    assert matches("/usb/Data_P", ["/usb/*"])
    assert not matches("/usb/Data_P", ["usb"])


def test_fastest_rise_time_is_used():
    config = NetConfig(rise_time_ns={"USB*": 4.0, "USB_D+": 0.5})
    assert rise_time_ns("/USB_D+", config) == 0.5
    assert rise_time_ns("/CLK", config) is None


def test_volts_from_the_name():
    for name, volts in [("+3V3", 3.3), ("/pwr/+5V", 5), ("12V", 12), ("+1.8V", 1.8), ("-12V", 12),
                        ("+3V3_MCU", 3.3), ("+3.3V", 3.3), ("VCC", None), ("/VBUS", None)]:
        assert volts_from_name(name) == volts, name
