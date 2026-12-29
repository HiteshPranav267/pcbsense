"""Decides which nets are fast, ground or power.

The settings file always wins. Net names are a fallback, and only a hint: a name says
what someone called a wire, not how fast it switches.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase

from pcbsense.config import NetConfig
from pcbsense.model import Confidence


@dataclass(frozen=True)
class FastNet:
    name: str
    confidence: Confidence
    reason: str


_AUTO_NAME = re.compile(r"^Net-\([^-]+-(.*)\)$")


def leaf(net: str) -> str:
    """The last part of a net name, in capitals: "/usb/D+" gives "D+".

    Sheet names are dropped on purpose. A power LED on a sheet called "USB" is not a USB
    signal. KiCad's automatic names, such as "Net-(U1-CLK)", give the pin name.
    """
    if net.startswith("unconnected-("):
        return ""
    auto = _AUTO_NAME.match(net)
    if auto:
        if "{slash}" in auto.group(1):  # a pin with many functions, e.g. PA5/SCK/ADC5
            return ""
        name = auto.group(1)
    else:
        name = net.rsplit("/", 1)[-1]
    return name.replace("{slash}", "/").replace("~{", "").replace("}", "").upper()


def display_name(net: str) -> str:
    """The name as KiCad shows it. Inside the file, "/" within a name is stored as {slash}."""
    return net.replace("{slash}", "/")


def matches(net: str, patterns: Iterable[str]) -> bool:
    """True if a pattern such as "USB_*" fits the full net name or its last part."""
    full, last = net.upper(), leaf(net)
    return any(
        fnmatchcase(full, p.upper()) or (last != "" and fnmatchcase(last, p.upper()))
        for p in patterns
    )


_GROUND = re.compile(
    r"^(?:[ADPS]?GND(?:[ADPS]|[_-]?\d+|_?(?:ANALOG|DIGITAL|PWR|POWER))?|GROUND|VSS[AD]?)$"
)
_POWER = re.compile(
    r"^(?:[+-]?\d+(?:V\d*|\.\d+V)(?:[_-].*|[A-Z])?"  # +3V3, 5V, +1.8V, +3V3_MCU
    r"|[+-]?V(?:CC|DD|BUS|BAT|IN|OUT|SYS|EE|PP|AA|REG|IO|CORE)[A-Z0-9_.+-]*"
    r"|[+-]?(?:PWR|VBAT|BAT|BATT)[+]?)$"
)


def is_ground(net: str, config: NetConfig) -> bool:
    return matches(net, config.ground) or bool(_GROUND.match(leaf(net)))


def is_power(net: str, config: NetConfig) -> bool:
    return not is_ground(net, config) and (
        matches(net, config.power) or bool(_POWER.match(leaf(net)))
    )


_VOLTS = re.compile(r"^[+-]?(\d+)(?:V(\d*)|\.(\d+)V)")


def volts_from_name(net: str) -> float | None:
    """+3V3 is 3.3, 12V is 12. Names such as VCC or VBUS do not say it."""
    found = _VOLTS.match(leaf(net))
    if not found:
        return None
    whole, after, decimals = found.groups()
    return float(f"{whole}.{after or decimals or 0}") or None


# Slow helper signals that share a name with a fast interface, e.g. HDMI_HPD or CLK_EN.
_SLOW_WORD = re.compile(
    r"^(?:N?EN|ENABLE|OE|N?RE?SE?T|N?RSTN?|N?INT|IRQ|N?DET|DETECT|HPD|CEC|SCL|SDA|LEDS?\d*"
    r"|V(?:CC|DD|BUS|BAT|IN|OUT|REF|TT|SYS|IO)?\d*|PWR|POWER|GND|N?FAULT|N?FLG|N?OC|ID|CC\d?|SEL|N?REQ|N?CLKREQ|N?WAKE|SHIELD|STAT"
    r"|MDIO|MDC|ZQ|[+-]?\d+V\d*|.*VREF.*|PG|PGOOD|N?ACT|ACTIVITY|LINK|SPEED|CFG\d*"
    r"|HOTPLUG|N?LED\d*|N?CLK(?:EN|SEL|RUN|DET|MODE?)\d*|MODE\d*)$"
)
_FAST_NAMES: list[tuple[str, re.Pattern[str]]] = [
    ("USB data", re.compile(r"USB.*(?:D[PMN+-]|[TR]X\d?[PN+-]|_[PN]|[+-])\d?$")),
    ("USB data", re.compile(r"^U?D[+-]\d?$")),
    ("a clock", re.compile(r"CLK|CLOCK|(?:^|[_\-. ])[A-Z]*SCK\d*(?:$|[_\-. ])")),
    ("Ethernet", re.compile(r"(?:^|[_\-. ])(?:ETH\d*|R?G?MII\d*|SGMII\d*|MDI\d*)(?:$|[_\-. ])")),
    ("HDMI", re.compile(r"HDMI|TMDS")),
    ("DDR memory", re.compile(r"(?:^|[_\-. ])(?:LP)?DDR\d*(?:$|[_\-. ])|^DQS?\d+[_-]?[PN+-]?$")),
]

# Names that come in + and - pairs but are power, sensing or audio, not fast signals.
_SLOW_PAIR = re.compile(
    r"BAT|VIN|VOUT|^V|^IN|^OUT|SPK|SPEAK|SENS|SNS|SHUNT|MOT|AUD|MIC|LED|AIN|ADC|COIL|CAN"
    r"|485|422|THERM|REF|^A\d*$|^B\d*$|LINE|HP|PWR|SW|LOAD|CELL"
)
_PAIR_ENDS = [("+", "-"), ("_P", "_N"), ("_DP", "_DM"), ("_DP", "_DN")]


def _pair_partner(net: str) -> str | None:
    for plus, minus in _PAIR_ENDS:
        if net.upper().endswith(plus):
            return net[: -len(plus)] + minus
        if net.upper().endswith(minus):
            return net[: -len(minus)] + plus
    return None


def find_fast_nets(nets: Iterable[str], config: NetConfig) -> dict[str, FastNet]:
    names = list(nets)
    by_upper = {name.upper() for name in names}
    result: dict[str, FastNet] = {}
    for net in names:
        if matches(net, config.ignore) or is_ground(net, config):
            continue
        if matches(net, config.fast) or matches(net, config.rise_time_ns):
            result[net] = FastNet(net, Confidence.HIGH, "listed in your settings file")
            continue
        if not config.guess_fast_from_names or is_power(net, config):
            continue
        last = leaf(net)
        words = [word for word in re.split(r"[_\-. /]+", last) if word]
        if not words or any(_SLOW_WORD.match(word) for word in words):
            continue
        kind = next((kind for kind, pattern in _FAST_NAMES if pattern.search(last)), None)
        if kind:
            result[net] = FastNet(net, Confidence.MEDIUM, f"the name looks like {kind}")
            continue
        partner = _pair_partner(net)
        if partner and partner.upper() in by_upper and not _SLOW_PAIR.search(last[:-1]):
            result[net] = FastNet(
                net, Confidence.LOW, "the name looks like half of a differential pair"
            )
    return result


def rise_time_ns(net: str, config: NetConfig) -> float | None:
    """Fastest rise time the settings give for this net, if any."""
    times = [t for pattern, t in config.rise_time_ns.items() if matches(net, [pattern])]
    return min(times, default=None)
