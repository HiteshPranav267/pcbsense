# Contributing

## Setup

You need [uv](https://docs.astral.sh/uv/). It installs Python for you if necessary.

```
git clone https://github.com/HiteshPranav267/pcbsense
cd pcbsense
uv sync
uv run pytest
uv run ruff check .
```

You do not need KiCad to run the tests.

## Reporting a false alarm

This is the most useful thing you can do. Please include:

- the finding's text from the report
- why you think it is wrong
- the board file, only if you are allowed to share it. A screenshot of the area also works.

## Changing the code

- **Fewer false alarms beat more findings.** If data is missing, report "not checked". Don't guess.
- **Test boards come from `tests/make_boards.py`.** Work out the right answer by hand first, write
  that in a comment, then run the code.
- **Gerber test files** in `tests/gerber` are written by a real KiCad from those boards (`tests/export_gerber.sh`, needs
  Docker). They must give the same findings.
- **Formulas** go in `physics/`. Each needs its source and valid range in the docstring, and a test
  against a value worked out by hand.
- **Wording** goes in `checks/ground_gap_text.py`. Write for a second-year student: short sentences,
  and explain a term the first time you use it.
- **No network access.** PCBSense must never upload a board or send usage data.
- PCBSense is under the MIT licence, and so is anything you contribute. Do not copy code from GPL
  projects, and do not commit someone else's board unless its licence
  allows it.

## Changing the manual

The source is in `docs/manual`. You need LaTeX (MiKTeX or TeX Live). After a change to the report,
take the screenshots again first:

```
uv run --with playwright python docs/manual/screenshots.py
cd docs/manual
latexmk -pdf PCBSense_User_Manual.tex
```

Then copy the PDF to `docs/`.

## Changing the interactive page

The page is in `src/pcbsense/app/web` (plain JavaScript, no build step). `session.py` answers it, `whatif.py` tries repairs.
`uv run pcbsense open` serves it. The web version is the same page with Python in the browser:

```
uv run python scripts/build_page.py
uv run python -m http.server -d _site
```

## Adding a check

A check is a function that takes a `Board` and a `Config` and returns a `CheckResult`. Put it in its
own file in `checks/`, add it to `ALL_CHECKS`, and add its rule ids to `KNOWN_RULES` in `config.py`.
It needs at least one board where it must stay quiet and one where it must speak up.
