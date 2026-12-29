"""Plain data classes shared by the parser, the checks and the reports.

Units are millimetres. Y points down, as in KiCad.
Nothing in this file knows about the KiCad file format.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

Point = tuple[float, float]


@dataclass(frozen=True)
class Track:
    """One straight or curved piece of copper track."""

    net: str
    layer: str
    width: float
    start: Point
    end: Point
    mid: Point | None = None  # set for arcs: a point on the curve between start and end


@dataclass(frozen=True)
class Via:
    net: str
    at: Point
    size: float
    drill: float
    layers: tuple[str, ...]  # every copper layer the barrel passes through


@dataclass(frozen=True)
class CopperPolygon:
    """A closed copper shape on one layer. The ring may contain KiCad's zero-width slits."""

    net: str
    layer: str
    points: tuple[Point, ...]
    holes: tuple[tuple[Point, ...], ...] = ()


@dataclass(frozen=True)
class Zone:
    """A copper zone. `outline` is what the user drew, `fills` is the real copper."""

    net: str
    name: str
    layers: tuple[str, ...]
    outline: tuple[Point, ...]
    fills: tuple[CopperPolygon, ...]
    fill_enabled: bool = True
    is_teardrop: bool = False
    clearance: float = 0.5  # KiCad's own default for a new zone
    min_thickness: float = 0.25


@dataclass(frozen=True)
class Pad:
    number: str
    net: str
    at: Point  # centre on the board, footprint rotation already applied
    size: Point
    shape: str
    angle: float  # degrees, absolute
    layers: tuple[str, ...]  # copper layers only
    drill: float = 0.0
    footprint: str = ""
    kind: str = ""  # what the schematic symbol says the pin is, e.g. power_in
    function: str = ""  # the pin's name on the symbol, e.g. VDD


@dataclass(frozen=True)
class Footprint:
    ref: str
    value: str
    library_id: str
    at: Point
    angle: float
    layer: str
    pads: tuple[Pad, ...] = ()
    fitted: bool = True  # False: marked "do not populate", so the place stays empty
    body: tuple[Point, ...] = ()  # four corners around the part, as drawn on the Fab layer


@dataclass(frozen=True)
class StackupLayer:
    name: str
    kind: str
    thickness: float | None = None
    epsilon_r: float | None = None


@dataclass
class Board:
    path: Path
    format_version: int
    generator: str
    thickness: float | None
    copper_layers: list[str]  # top to bottom
    nets: list[str]
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    zones: list[Zone] = field(default_factory=list)
    footprints: list[Footprint] = field(default_factory=list)
    copper_shapes: list[CopperPolygon] = field(default_factory=list)
    edge_paths: list[tuple[Point, ...]] = field(default_factory=list)
    stackup: list[StackupLayer] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    from_gerber: bool = False
    unnamed: frozenset[str] = frozenset()  # Gerber only: nets that PCBSense had to number

    def shown(self, x: float, y: float) -> Point:
        """A place as the user's own program shows it. In Gerber files Y points up."""
        return (x, 0.0 - y) if self.from_gerber else (x, y)

    @property
    def pads(self) -> list[Pad]:
        return [pad for footprint in self.footprints for pad in footprint.pads]


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def rank(self) -> int:
        return ["info", "low", "medium", "high"].index(self.value)


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    def lowered(self) -> Confidence:
        return Confidence.MEDIUM if self is Confidence.HIGH else Confidence.LOW


@dataclass
class Finding:
    rule_id: str
    title: str
    severity: Severity
    confidence: Confidence
    net: str
    layer: str
    x: float | None
    y: float | None
    measured: str
    limit: str
    what: str
    why: str
    fix: str
    bench_test: str
    related_nets: list[str] = field(default_factory=list)
    # Drawing data for the report. Each entry is a list of points in mm.
    gap_paths: list[list[Point]] = field(default_factory=list)
    return_paths: list[list[Point]] = field(default_factory=list)  # one for each gap path
    reference_layers: list[str] = field(default_factory=list)


class CheckStatus(StrEnum):
    CHECKED = "checked"
    PARTIAL = "partly checked"
    NOT_CHECKED = "not checked"


@dataclass(frozen=True)
class RailLoad:
    """What the power check worked out for one part on one power net."""

    net: str
    source: str
    part: str
    amps: float
    volts: float | None  # nominal, if it is known
    drop_low: float  # volts lost on the way, cool board and full copper thickness
    drop_high: float  # the same for a warm board and thinner copper


@dataclass
class CheckResult:
    """What one check did. A check that could not run says so instead of passing."""

    name: str
    status: CheckStatus
    summary: str
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    muted: int = 0
    checked_nets: list = field(default_factory=list)  # nets.FastNet: name, confidence, reason
    loads: list[RailLoad] = field(default_factory=list)
