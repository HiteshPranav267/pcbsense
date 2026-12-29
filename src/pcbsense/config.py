"""Settings, read from an optional TOML file.

A misspelt setting is an error, not a silent no-op. A check that quietly ignores
your configuration is worse than one that stops.
"""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


class ConfigError(Exception):
    """The settings file cannot be used. The message is meant for the user."""


@dataclass
class NetConfig:
    fast: list[str] = field(default_factory=list)
    ground: list[str] = field(default_factory=list)
    power: list[str] = field(default_factory=list)
    ignore: list[str] = field(default_factory=list)
    guess_fast_from_names: bool = True
    rise_time_ns: dict[str, float] = field(default_factory=dict)


@dataclass
class GroundGapConfig:
    """Every default is a judgement call. The reason for each one is written next to it."""

    # KiCad's usual minimum copper clearance is 0.2 mm. Shorter gaps than that are
    # rounding at the edge of a fill, not a slot someone could have drawn.
    min_gap_mm: float = 0.2

    # Current must go around a hole. A hole D mm across adds at most about D mm of detour.
    # The clearance around a normal via (0.8 mm via + 0.5 mm each side) is 1.8 mm across,
    # and around a 2 mm through-hole pad it is 3 mm. So 3 mm ignores both.
    min_detour_mm: float = 3.0

    # A track can also run along a narrow slot without crossing it. The detour is then
    # small, but the impedance is wrong for the whole run. 5 mm is well past any pad area.
    long_run_mm: float = 5.0

    # Tracks always leave the plane for a moment at their own pads and vias. KiCad's default
    # zone clearance is 0.5 mm, so 1 mm covers it with margin.
    pad_escape_mm: float = 1.0

    # How far to look for the end of a slot. Past this the exact length does not change
    # the advice, so the detour is reported as "20 mm or more".
    search_radius_mm: float = 10.0

    # A detour or run this long is marked high severity: it adds roughly 5 to 10 nH or
    # more (about 0.5 to 1 nH per mm of loop, a common rule of thumb).
    high_severity_mm: float = 10.0

    # A layer counts as a plane when ground and power copper fill this share of the board.
    # Below it, the copper is usually a local patch.
    plane_min_coverage: float = 0.3

    # Gaps closer together than this are one layout problem, so they become one finding.
    group_distance_mm: float = 3.0

    # Ground copper on the same layer, this close to the track, carries some of the return
    # current. The gap then matters less, so confidence and severity are lowered.
    coplanar_distance_mm: float = 0.5


@dataclass
class RailConfig:
    """Who supplies one power net, and how much current each part takes from it, in amps.

    A board file does not say this, and the chip's datasheet only gives a limit. So it is
    always the user who knows it. Nothing is guessed.
    """

    source: str
    loads: dict[str, float]
    volts: float | None = None  # None: read it from the net name, e.g. +3V3


@dataclass
class PowerConfig:
    """Without rails, nothing is checked. The reason for each default is next to it."""

    # 10 °C is the usual cautious choice with the IPC-2221 formula. It keeps the board cool
    # enough that parts next to the track do not notice.
    max_rise_c: float = 10.0

    # 40 °C on top of a warm box (60 °C) is 100 °C, too hot to touch and close to where
    # ordinary FR-4 starts to soften (from about 130 °C).
    high_rise_c: float = 40.0

    # Many 3.3 V and 5 V chips accept 5 % less than their nominal supply. The regulator is
    # often 1 to 2 % off by itself, so 3 % is left for the copper.
    max_drop_percent: float = 3.0

    # 1 oz copper, the usual choice. Only used if the board's own stackup does not say it.
    copper_um: float = 35.0

    # A short thin piece gives its heat to the wider copper at both ends. The formula is for
    # a long track, so it does not fit there. 3 mm covers the narrow way into a chip's pin.
    short_neck_mm: float = 3.0

    rails: dict[str, RailConfig] = field(default_factory=dict)


@dataclass
class DecouplingConfig:
    # Microchip's layout guide for its controllers says: "ensure that the trace length from the
    # pin to the capacitor is no greater than 0.25 inch (6 mm)".
    max_track_mm: float = 6.0

    # Current spreads out in a copper area, so a millimetre there adds far less inductance than
    # a millimetre of track. By the usual formulas it is between 1/4 (a small area on a 2-layer
    # board) and 1/100 (a plane right above ground). 1/10 lies between them.
    zone_factor: float = 0.1

    # Smaller capacitors only help against very fast noise. Larger ones are normally
    # electrolytic, and those react too slowly. 100 nF is the usual value.
    min_nf: float = 10.0
    max_uf: float = 22.0

    # Parts that need no capacitor, e.g. because the datasheet says so.
    ignore: list[str] = field(default_factory=list)


@dataclass
class GerberConfig:
    """What Gerber files do not say. Only used for those."""

    # Net name to places on its copper, e.g. GND = ["B.Cu 12.5 30.1"]: layer, X and Y in mm.
    names: dict[str, list[str]] = field(default_factory=dict)

    # File to layer, e.g. "PWR.art" = "In1.Cu". Also possible: outline, drill and skip.
    layers: dict[str, str] = field(default_factory=dict)


@dataclass
class RulesConfig:
    mute: list[str] = field(default_factory=list)


@dataclass
class Config:
    nets: NetConfig = field(default_factory=NetConfig)
    ground_gap: GroundGapConfig = field(default_factory=GroundGapConfig)
    power: PowerConfig = field(default_factory=PowerConfig)
    decoupling: DecouplingConfig = field(default_factory=DecouplingConfig)
    gerber: GerberConfig = field(default_factory=GerberConfig)
    rules: RulesConfig = field(default_factory=RulesConfig)


KNOWN_RULES = (
    "GND-GAP", "GND-NONE", "GND-POWER-REF", "PWR-WIDTH", "PWR-DROP", "CAP-NONE", "CAP-FAR",
)


def load_config(path: str | Path | None) -> Config:
    if path is None:
        return Config()
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"Settings file not found: {path}") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"Cannot read {path.name}: {error}") from None
    config = parse_config(data)
    unknown = [rule for rule in config.rules.mute if rule not in KNOWN_RULES]
    if unknown:
        raise ConfigError(
            f"Unknown rule in [rules] mute: {', '.join(unknown)}. "
            f"Known rules: {', '.join(KNOWN_RULES)}"
        )
    return config


def parse_config(data: dict[str, Any]) -> Config:
    sections = {
        "nets": NetConfig, "ground_gap": GroundGapConfig, "power": PowerConfig,
        "decoupling": DecouplingConfig, "gerber": GerberConfig, "rules": RulesConfig,
    }
    unknown = set(data) - set(sections)
    if unknown:
        raise ConfigError(f"Unknown section: [{sorted(unknown)[0]}]")
    config = Config(**{
        name: _section(cls, name, data.get(name, {})) for name, cls in sections.items()
    })
    for key in ("max_rise_c", "copper_um"):
        if getattr(config.power, key) <= 0:
            raise ConfigError(f"[power] {key} must be above 0")
    _check_gerber(config.gerber)
    config.power.rails = {net: _rail(net, rail) for net, rail in config.power.rails.items()}
    return config


def _check_gerber(gerber: GerberConfig) -> None:
    for name, places in gerber.names.items():
        if not name or not isinstance(places, list) or not places or not all(
            isinstance(place, str) for place in places
        ):
            raise ConfigError(f'[gerber.names] "{name}" needs places on its copper, '
                              'e.g. ["B.Cu 12.5 30.1"]')
    for file, layer in gerber.layers.items():
        if not isinstance(layer, str) or not re.fullmatch(
            r"F\.Cu|B\.Cu|In[1-9]\d?\.Cu|outline|drill|skip", layer
        ):
            raise ConfigError(f'[gerber.layers] "{file}" must be F.Cu, In1.Cu, In2.Cu ... B.Cu, '
                              "outline, drill or skip")


def _rail(net: str, data: Any) -> RailConfig:
    label = f'[power.rails."{net}"]'
    if not isinstance(data, dict):
        raise ConfigError(f"{label} must be a section")
    unknown = set(data) - {"source", "loads", "volts"}
    if unknown:
        raise ConfigError(f"Unknown setting '{sorted(unknown)[0]}' in {label}")
    source, loads, volts = data.get("source"), data.get("loads"), data.get("volts")
    if not isinstance(source, str) or not source:
        raise ConfigError(f'{label} needs the part that supplies it, e.g. source = "U3"')
    if not isinstance(loads, dict) or not loads or not all(
        _is_number(amps) and 0 < amps < math.inf for amps in loads.values()
    ):
        raise ConfigError(f"{label} needs parts and their current in amps, "
                          "e.g. loads = { U1 = 0.3 }")
    if source in loads:
        raise ConfigError(f"{label}: {source} cannot be the source and a load")
    if volts is not None and not (_is_number(volts) and 0 < volts < math.inf):
        raise ConfigError(f"{label} volts must be a number above 0")
    return RailConfig(source, {part: float(amps) for part, amps in loads.items()}, volts)


def _section(cls: type, name: str, data: Any) -> Any:
    if not isinstance(data, dict):
        raise ConfigError(f"[{name}] must be a section")
    defaults = cls()
    known = {f.name for f in fields(cls)}
    for key, given in data.items():
        if key not in known:
            raise ConfigError(f"Unknown setting '{key}' in [{name}]")
        if key == "rails":  # tables in a table: they are checked one by one, in _rail
            if not isinstance(given, dict):
                raise ConfigError("[power] rails must be a section for each power net")
            continue
        if cls is GerberConfig:
            if not isinstance(given, dict):
                raise ConfigError(f"[gerber] {key} must be a section")
            continue
        _check_type(f"[{name}] {key}", given, getattr(defaults, key))
    return cls(**data)


def _is_number(item: Any) -> bool:
    return isinstance(item, int | float) and not isinstance(item, bool)


def _check_type(label: str, given: Any, default: Any) -> None:
    if isinstance(default, bool):
        ok, expected = isinstance(given, bool), "true or false"
    elif isinstance(default, float):
        ok, expected = _is_number(given) and given >= 0, "a number, 0 or more"
    elif isinstance(default, list):
        ok = isinstance(given, list) and all(isinstance(item, str) for item in given)
        expected = 'a list of text, e.g. ["USB_*"]'
    else:
        ok = isinstance(given, dict) and all(_is_number(v) and v > 0 for v in given.values())
        expected = "a table of net name = nanoseconds above 0"
    if not ok:
        raise ConfigError(f"{label} must be {expected}")
