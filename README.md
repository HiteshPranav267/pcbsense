# PCBSense

![The practice board in 3D with its two layers pulled apart. The red area is the loop between a signal and its return current, which has to go around a slot](docs/page.png)

PCBSense reads a finished KiCad board, or the Gerber files of a board from any other program, and finds three kinds of mistakes: fast signals that cross a gap in
their ground plane, supply tracks that are too thin for their current, and chips without a capacitor close to
their supply pins. It explains each one: what is
wrong, why it matters, how to fix it, and how to test it on the bench.

KiCad's design rule check tells you whether a board can be made. It won't normally tell you that
your USB pair runs across a slot in the ground plane. That board passes DRC, comes back from the
fab, and then misbehaves.

It needs no KiCad installation and never uploads anything.

## How to use it

**Live page: [hiteshpranav267.github.io/pcbsense](https://hiteshpranav267.github.io/pcbsense/)**. Nothing to install. It starts with a practice
board that has two mistakes and shows you how to find and repair them.

1. Press **Send a signal** and watch its return current walk around the gap.
2. Press **3D** to turn the board and pull its layers apart. The red area is the loop between the signal and its return current.
3. Open **Try a repair**: take a track out of the ground copper, or change the clearance, before you touch KiCad.
4. Press **Open your board**, or drop your own `.kicad_pcb` file or [Gerber files](#gerber-files) on the page. The checker runs inside your browser,
   so your board is not sent anywhere.
5. Under **Fast nets**, tick your fast signals. The board is checked again at once.
6. Under **Currents**, say where a supply comes from and how much each part takes. PCBSense works out the current
   in every piece of track, how warm it gets and how much voltage is lost. **Show me on a practice board** has an example.
7. Press **Save report** to keep the result.

### On your own computer

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/HiteshPranav267/pcbsense
cd pcbsense
uv run pcbsense open
```

This opens the same page, only faster with large boards. With `uv run pcbsense open my_board.kicad_pcb` it also checks again
every time KiCad saves the board. On Windows you can drop a board file on `PCBSense.cmd`.

For your own board, first refill zones in KiCad (press B) and save.
KiCad 6 to 10 files are supported. No KiCad board? See [Gerber files](#gerber-files).

| Command | What it does |
|---|---|
| `pcbsense open board.kicad_pcb` | Opens the interactive page |
| `pcbsense info board.kicad_pcb` | Lists layers, nets, tracks, vias and zones |
| `pcbsense check board.kicad_pcb --out report.html` | Checks the board and writes the report |
| `... --json report.json` | The same results for other programs |
| `... --checklist checklist.md` | A checklist for powering the board the first time |
| `... --config pcbsense.toml` | Uses your settings |
| `... --fail-on high` | Exits with code 1 if anything is that severe, for CI |

In all of them, `board.kicad_pcb` can also be a `.zip` or a folder with Gerber files.

## Gerber files

Altium, Eagle, EasyEDA, OrCAD, Allegro and every other layout program can write Gerber files. They are what you send to
the board maker. Drop the `.zip` or the folder on the page, with the drill files in it. To try it, use
[examples/demo-gerber.zip](examples/demo-gerber.zip).

Gerber files are drawings of the copper. How much can be checked depends on what else is in the files:

| What you have | Ground gaps | Supply tracks | Capacitors |
|---|---|---|---|
| The board itself, as `.kicad_pcb` | yes | yes | yes |
| Gerber **X2**, or any Gerber with an **IPC-D-356** netlist | yes | yes, once you enter the currents | no |
| Plain Gerber | yes, after you tap the ground copper and the fast tracks | no | no |

PCBSense never guesses which copper is ground. It shows you the largest piece, and you say yes or no. If the names of the
files do not tell which layer is which, it asks that too. On the command line, both go into the settings file:

```toml
[gerber.names]
GND = ["B.Cu 30.0 -10.0"]      # a place on the copper: layer, x, y

[gerber.layers]
"PWR.art" = "In2.Cu"
```

Try it: `uv run pcbsense check examples/demo-gerber.zip --config examples/demo-gerber.toml`

**Better than Gerber, if you can:** KiCad is free and opens boards from Altium, Eagle, EasyEDA and others (in the PCB Editor:
File > Import Non-KiCad Board File). Save that as `.kicad_pcb`, look it over, and all checks can run.

## The manual

[<img src="docs/manual/cover.png" alt="Cover of the PCBSense manual" width="220">](docs/PCBSense_User_Manual.pdf)

[**PCBSense: Setup and Everyday Use**](docs/PCBSense_User_Manual.pdf) (PDF) goes from an empty
computer to a repaired board, with screenshots. The contents, the numbers on the pictures and the
flowchart are clickable, and it ends with a bring-up sheet you can fill in. Download it for that:
GitHub's preview does not show the form fields.

![A finding from the report: a USB pair crossing a slot in the ground plane](docs/finding.png)

*One finding in the report that `pcbsense check` writes.*

## Tell it which nets are fast

Without settings, PCBSense guesses from net names such as `USB_D+` or `SPI_CLK`. A guess never gets
high confidence. It is better to say so yourself:

```toml
[nets]
fast = ["USB_*", "*CLK*"]

[nets.rise_time_ns]
"USB_D*" = 0.5
```

[examples/pcbsense.toml](examples/pcbsense.toml) lists every setting with its default.

## Tell it the currents

A board file does not say how much current flows, so PCBSense asks instead of guessing. Use the **Currents** tab, or:

```toml
[power.rails."+3V3"]
source = "U3"                     # the regulator that supplies this net
loads = { U1 = 0.3, U2 = 0.05 }   # the most each part takes, in amps
```

![The +5V track of a practice board, too thin for the 2 A that flows through it](docs/manual/figures/page_currents.png)

Try it: `uv run pcbsense check examples/demo-power.kicad_pcb --config examples/demo-power.toml`

It solves the copper as a network of resistors, so a thin branch is only judged by its own current, and two
tracks side by side share theirs.

## Capacitors at the supply pins

Every chip needs a small capacitor right next to its supply pins. This check needs no settings. KiCad writes into the
board file which pins are supply pins, if the board was made from a schematic.

PCBSense follows the copper from each supply pin to the nearest capacitor. The length of the track counts, not the
distance through the air, because the track is what has the inductance. A millimetre of copper area counts as a tenth of
a millimetre of track. The practice board for currents has such a mistake too.

## What it reports

| Rule | Meaning |
|---|---|
| `GND-GAP` | A fast track crosses a slot, a row of merged clearance holes, a plane split or an empty area |
| `GND-NONE` | Fast tracks have no ground plane on another layer |
| `GND-POWER-REF` | Information only: the plane under the track is power, not ground |
| `PWR-WIDTH` | A supply track is narrower than IPC-2221 asks for at its current (10 °C warmer, unless you change it) |
| `PWR-DROP` | More than 3 % of the supply voltage is lost on the way to a part |
| `CAP-NONE` | A supply pin has no capacitor to ground, or only large ones that react too slowly |
| `CAP-FAR` | There is more than 6 mm of track between a supply pin and the nearest useful capacitor |

If zones are unfilled, no fast net is found, no current is given or no supply pin is marked, it says "not checked". It does not say "passed".

## Results so far

Run on the 13 demo boards that ship with KiCad:

| | |
|---|---|
| Boards with fast nets to check | 10 |
| Ground gaps reported | 20 |
| Copper really missing at that spot | 20 of 20, judged from drawings |
| Of those, not worth acting on | 3 |
| Same findings from Gerber X2 files of these boards | 13 of 13 boards |
| Findings on the four most complex boards (Jetson Thor, CM5, RoyalBlue54L, Tiny Tapeout) | 0 |

These boards were also used to tune the net-name rules, and nobody has measured them on a bench.
[docs/validation.md](docs/validation.md) has the full list and how the zeros were checked.

For the supply tracks there is no such list, because the real currents of these boards are not known. What was
checked is the resistor network: on 1021 nets of the same 13 boards, it joins exactly the pins that a second,
separate method joins.

The capacitor check looked at 206 supply pins on 12 of the boards:

| | |
|---|---|
| Findings | 21, on 7 boards |
| The file or the drawing agrees with the finding | 21 of 21 |
| Of those, probably harmless | 7 |
| Supply pins that passed | 179, all with a capacitor within 5.2 mm in a straight line |

**Tested:** 505 automated tests, including 40 small boards whose answers were worked out by hand. Gerber files from
more than a dozen other programs were opened too, but nobody has checked by hand what was found on those.
**Not proved:** nothing here is a formal proof. The return-path detour is a geometric estimate, not
a field simulation. IPC-2221 is a fit to measurements of single tracks. A plane close by makes a track cooler than it says.

## Known limits

- It checks ground gaps, supply tracks and capacitors. The heat of parts is planned, not done.
- From Gerber files it cannot check capacitors, because they do not say what a part is. Copper areas that touch no pad and
  are smaller than 50 mm² are taken for text. A very large set (14 layers) takes about 20 seconds to open.
- The capacitor check does not know how many capacitors a chip needs or which values. It does not check the way from the
  capacitor to ground. Its measured way can be up to about 1.3 mm short, because copper inside pads and vias is not counted.
- The supply check covers the way to the part. The loss on the way back through ground comes on top. The current in
  vias is not judged, and the narrow places of a zone count for the voltage but not for the heat.
- If a chip has several supply pins, they are assumed to share its current equally.
- It works from the track's centre line and treats rounded pads as rectangles.
- It does not check for missing ground vias where a signal changes layers.
- It does not check whether every piece of ground copper is really connected.
- In 3D, the height of the parts is only sketched, because the board file does not contain it. With the layers pulled
  apart, the loop looks much taller than it is. Move the slider to the left for the real thickness.
- A tried-out repair is an estimate. The copper is filled in by a simple rule, not by KiCad, and a track you take away
  gets no new route.
- It is an early warning, not a sign-off. Run KiCad's DRC too.

## Lessons from building it

- KiCad 10 stores net names on every track instead of numbers. The two Python parsers we tried
  crash on it, so PCBSense has its own small reader.
- "No findings" is only useful if you can show the tool really looked.
- One limit, on how far the return current must detour, removed the false alarms from via and pin
  clearances better than any list of special cases.
- Ask instead of guessing. The largest copper area of a Gerber set is usually ground, but on 2 of our 11 test boards the
  supply plane is just as large. A tool that guesses there can be wrong without a warning.
- Compare with a second method. The first version of the resistor network missed copper that only overlaps at its
  edges, and thin spokes in large zones. Merging the shapes in another way showed both within minutes.

[docs/notes.md](docs/notes.md) explains the physics and the code from the beginning.
[CONTRIBUTING.md](CONTRIBUTING.md) covers setup and how to report a false alarm.

## Licence

[MIT](LICENSE). You can use, change and share it, as long as you keep the licence text.
