"""Works out what each file of a Gerber set is: a copper layer, the outline, or nothing we need.

X2 files say it themselves. For the others there are only hints: what the program wrote in a
comment, the file extension, words in the name. If the hints do not give one clear order of the
copper layers, the user is asked. A wrong order would give wrong answers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from pcbsense.parser.gerber import read_attributes

TOP, BOTTOM, OUTLINE, DRILL, SKIP = "F.Cu", "B.Cu", "outline", "drill", "skip"


@dataclass(frozen=True)
class Guess:
    """What a file seems to be. `order` sorts inner copper layers from top to bottom."""

    kind: str  # top, bottom, inner, copper (which one is not known), outline, drill or skip
    order: int | None = None
    family: str = ""  # numbers can only be compared if they were counted the same way
    negative: bool = False  # it may show where there is no copper


class LayersUnclear(ValueError):
    """The user has to say which file is which layer."""

    def __init__(self, message: str, files: list[tuple[str, str]]) -> None:
        super().__init__(message)
        self.files = files  # name, and our guess: F.Cu, B.Cu, outline, drill, skip or ""


def from_function(function: tuple[str, ...]) -> Guess | None:
    """The .FileFunction of X2 (specification 5.6.3)."""
    if not function:
        return None
    kind = function[0].lower()
    if kind == "copper" and len(function) > 1:
        number = re.fullmatch(r"L(\d+)", function[1], re.IGNORECASE)
        side = function[2].lower() if len(function) > 2 else ""
        order = int(number.group(1)) if number else None
        name = {"top": "top", "bot": "bottom"}.get(side, "inner")
        return Guess(name, order, "x2")
    if kind == "profile":
        return Guess("outline")
    if kind in ("plated", "nonplated", "mixedplating"):
        return Guess("drill")
    return Guess("skip")


def job_file(text: str) -> tuple[dict[str, tuple[str, ...]], dict]:
    """A .gbrjob file: the function of each file, and facts such as the board thickness."""
    try:
        data = json.loads(text)
        files = data.get("FilesAttributes") or []
        return ({
            PurePosixPath(f["Path"].replace("\\", "/")).name.lower():
                tuple(f["FileFunction"].split(","))
            for f in files if f.get("Path") and f.get("FileFunction")
        }, data)
    except (ValueError, AttributeError, TypeError, KeyError):
        return {}, {}


_EXTENSIONS = {
    "top": "gtl cmp top tl",
    "bottom": "gbl sol bot bl",
    "outline": "gko gm1 gm gml gme oln outline ko",
    "drill": "drl drd xln exc",
    "skip": "gts gbs stc sts smt smb ts bs stoptop stopbot gto gbo plc pls to bo sst ssb gtp gbp "
            "crc crs pastetop pastebot gpt gpb apr posi positop posibot fab ast asb",
}
_BY_EXTENSION = {ext: kind for kind, all_ in _EXTENSIONS.items() for ext in all_.split()}
_NOT_COPPER = re.compile(
    r"mask|solder|paste|silk|legend|overlay|assembl|assy|asy|(?:^|_)fab|courtyard|adhes|glue|stencil"
    r"|drawing|drill|hole|cream|screen|symbol|resist|(?:^|_)(?:sm|ss|sp)[tbcsp](?:_|$)|slk|plac"
    r"|(?:^|_)(?:spc|sps|smc|sms|notes?|dim|info|report)(?:_|$)"
)
_OUTLINE = re.compile(r"outl|edge|profile|contour|border|keepout|board_?shape|mechanical_?1(?:_|$)")
_TOP = re.compile(
    r"(?:^|_)(?:top|f_?cu|front|primary|prm|component_?side|comp)(?:_|$|\d|layer|copper)"
)
_BOTTOM = re.compile(r"(?:^|_)(?:bottom|bot|b_?cu|back|secondary|sec)(?:_|$|\d|layer|copper)")
_NUMBER = re.compile(
    r"(?:^|_)(l|lyr|layer|inner|inner_?layer|in|int|cu|copper|copper_?layer|copper_?inner_?l|gnd|"
    r"pwr|vcc|signal|sig|mid|mid_?layer|conductive|plane|art)_?(\d{1,2})(?:_|$)"
)


def _plain(name: str) -> str:
    """BoardOutline and F.Cu become board_outline and f_cu."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def from_name(name: str) -> Guess | None:
    path = PurePosixPath(name.replace("\\", "/"))
    extension = path.suffix[1:].lower() or path.name.lower()
    known = _BY_EXTENSION.get(extension)
    if known:
        return Guess(known)
    inner = re.fullmatch(r"(g|gl|in|ly|gp)(\d{1,2})", extension)
    if inner:
        plane = inner.group(1) == "gp"
        return Guess("inner", int(inner.group(2)), "." + inner.group(1), plane)
    if re.fullmatch(r"gm\d+|g[dg]\d+", extension):
        return Guess("skip")
    return from_words(_plain(path.stem))


def from_words(words: str) -> Guess | None:
    if _OUTLINE.search(words):
        return Guess("outline")
    if re.search(r"drill|(?:^|_)drl", words) and not re.search(r"draw|map|dwg|legend|guide", words):
        return Guess("drill")
    if _NOT_COPPER.search(words):
        return Guess("skip")
    number = _NUMBER.search(words)
    if _TOP.search(words):
        return Guess("top")
    if _BOTTOM.search(words):
        return Guess("bottom")
    if number:
        family = {"lyr": "layer", "l": "layer"}.get(number.group(1), number.group(1))
        return Guess("inner", int(number.group(2)), family)
    return None


def identify(name: str, text: str, job: Mapping[str, tuple[str, ...]],
             numbers: Mapping[str, int]) -> Guess | None:
    """All hints for one Gerber file, the surest first. None: no idea."""
    short = PurePosixPath(name.replace("\\", "/")).name
    function = read_attributes(text).get(".FileFunction") or job.get(short.lower(), ())
    said = from_function(function)
    if said:
        return said
    head = text[:20_000]
    by_name = from_name(name)
    altium = re.search(r"G04\s*Layer_Physical_Order=(\d+)", head)
    if altium:
        guess = by_name or Guess("copper")
        return Guess("inner" if guess.kind not in ("top", "bottom") else guess.kind,
                     int(altium.group(1)), "altium", guess.negative)
    etched = {
        e.strip().upper() for e in re.findall(r"G04 Layer:\s+ETCH/([^*\r\n]+)\*", head)
    } & {
        v.strip().upper() for v in re.findall(r"G04 Layer:\s+(?:VIA CLASS|PIN)/([^*\r\n]+)\*", head)
    }
    if len(etched) == 1:  # Allegro lists what it put on the film
        layer = etched.pop()
        if layer in ("TOP", "BOTTOM"):
            return Guess(layer.lower())
        if layer in numbers:
            return Guess("inner", numbers[layer], "allegro")
        return by_name if by_name and by_name.kind == "inner" else Guess("copper")
    if by_name:
        return by_name
    for note in re.findall(r"%(?:LN|IN)([^*%]+)\*%", head):
        guess = from_words(_plain(note))
        if guess:
            return guess
    return None


def arrange(guesses: Mapping[str, Guess | None], chosen: Mapping[str, str]) -> dict[str, str]:
    """Name the copper layers from top to bottom: file name to F.Cu, In1.Cu ... B.Cu.

    `chosen` is what the user said. It wins over every guess.
    """
    copper: dict[str, list[str]] = {"top": [], "bottom": [], "copper": []}
    inner: list[tuple[str, Guess]] = []
    result: dict[str, str] = {}
    fixed_inner: dict[str, int] = {}
    for name, guess in guesses.items():
        choice = chosen.get(name)
        if choice is not None:
            number = re.fullmatch(r"In(\d+)\.Cu", choice)
            if number:
                fixed_inner[name] = int(number.group(1))
            elif choice in (TOP, BOTTOM):
                copper["top" if choice == TOP else "bottom"].append(name)
            else:
                result[name] = choice
        elif guess is None or guess.kind == "skip":
            result[name] = SKIP
        elif guess.kind in ("outline", "drill"):
            result[name] = guess.kind
        elif guess.kind == "inner":
            inner.append((name, guess))
        else:
            copper[guess.kind].append(name)

    problem = ""
    if not (copper["top"] or copper["bottom"]) and len(inner) >= 2 and not copper["copper"]:
        # Zuken counts Conductive-1, Conductive-2 ... and never says top or bottom.
        inner.sort(key=lambda item: (item[1].order or 0))
        if inner[0][1].order == 1:
            copper["top"], copper["bottom"] = [inner[0][0]], [inner[-1][0]]
            inner = inner[1:-1]
    if copper["copper"]:
        problem = "It is not clear which layer these files are: " + ", ".join(copper["copper"])
    for side, word in (("top", "top"), ("bottom", "bottom")):
        if len(copper[side]) > 1:
            problem = (f"More than one file looks like the {word} copper: "
                       f"{', '.join(copper[side])}. Is this more than one board?")
    orders = [guess.order for _, guess in inner]
    same_count = len({guess.family for _, guess in inner}) <= 1
    if inner and (None in orders or not same_count or len(set(orders)) < len(orders)
                  or fixed_inner):
        problem = problem or ("The order of the inner layers is not clear: "
                              + ", ".join(name for name, _ in inner))
    if len(set(fixed_inner.values())) < len(fixed_inner):
        problem = problem or "Two files were given the same layer."
    if not problem and not (copper["top"] or copper["bottom"]):
        problem = "No file was recognised as the top or bottom copper."
    if not problem and (inner or fixed_inner) and not (copper["top"] and copper["bottom"]):
        side = "bottom" if copper["top"] else "top"
        problem = f"No file was recognised as the {side} copper."

    inner_names = [name for name, _ in sorted(inner, key=lambda item: item[1].order or 0)]
    inner_names += sorted(fixed_inner, key=fixed_inner.get)
    if problem:
        said = {name: TOP for name in copper["top"][:1]} | {
            name: BOTTOM for name in copper["bottom"][:1]
        } | result
        if "inner" not in problem and not copper["copper"]:
            said |= {name: f"In{i}.Cu" for i, name in enumerate(inner_names, 1)}
        raise LayersUnclear(problem, [(name, said.get(name, "")) for name in guesses])
    result |= {copper["top"][0]: TOP} if copper["top"] else {}
    result |= {name: f"In{i}.Cu" for i, name in enumerate(inner_names, 1)}
    result |= {copper["bottom"][0]: BOTTOM} if copper["bottom"] else {}
    return result
