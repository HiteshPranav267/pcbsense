"""Settings, read from an optional TOML file.

A misspelt setting is an error, not a silent no-op. A check that quietly ignores
your configuration is worse than one that stops.
"""

from __future__ import annotations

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
class RulesConfig:
    mute: list[str] = field(default_factory=list)


@dataclass
class Config:
    nets: NetConfig = field(default_factory=NetConfig)
    ground_gap: GroundGapConfig = field(default_factory=GroundGapConfig)
    rules: RulesConfig = field(default_factory=RulesConfig)


KNOWN_RULES = ("GND-GAP", "GND-NONE", "GND-POWER-REF")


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
    sections = {"nets": NetConfig, "ground_gap": GroundGapConfig, "rules": RulesConfig}
    unknown = set(data) - set(sections)
    if unknown:
        raise ConfigError(f"Unknown section: [{sorted(unknown)[0]}]")
    return Config(**{
        name: _section(cls, name, data.get(name, {})) for name, cls in sections.items()
    })


def _section(cls: type, name: str, data: Any) -> Any:
    if not isinstance(data, dict):
        raise ConfigError(f"[{name}] must be a section")
    defaults = cls()
    known = {f.name for f in fields(cls)}
    for key, given in data.items():
        if key not in known:
            raise ConfigError(f"Unknown setting '{key}' in [{name}]")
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
