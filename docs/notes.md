# Notes: how PCBSense works

Plain-English notes on the ideas in the code. Read these before an interview about it.

## 1. Why a gap in the ground plane matters

Current always flows in a loop. If 10 mA goes out along a track, 10 mA must come back.

- **Slow signals:** the return current takes the path of least *resistance*. It spreads out over
  the whole plane.
- **Fast signals:** the return current takes the path of least *inductance*. That is the
  smallest loop, so it flows in the plane right under the track.

Cut a slot in the plane and the current has to walk around it:

```
        plane            slot           plane
  ─────────────────┐            ┌─────────────────
  track ═══════════╪════════════╪════════════════►
  return ◄─────────┤            ├─────────◄───────
                   │     ▲      │
                   └─────┼──────┘
                         └ the return goes down to the end of the slot and back
```

**Worked example (tests/boards/slot_under_track).** The slot runs from y = 10 to y = 28 and the
track crosses at y = 20. The ends are 10 mm and 8 mm away. The current uses the nearer one:
8 mm there and 8 mm back, a detour of **16 mm**.

**"Fast" means rise time, not clock rate.** A 1 MHz clock with 1 ns edges is fast. The useful
rule: a path matters once it is longer than about 1/6 of the distance the edge covers. For a
1 ns edge in FR-4 (Er_eff = 4):

```
speed        = 299.8 / sqrt(4) = 149.9 mm per ns
edge length  = 149.9 mm
one sixth    = 25 mm
```

## 2. Reading the file

A `.kicad_pcb` file is nested brackets: `(via (at 10 20) (size 0.8))`. `sexpr.py` turns that into
nested Python lists with a stack: `(` pushes a new list, `)` pops it. It is the same idea as
matching brackets with `std::stack` in C++.

Three things in the format are easy to get wrong:

| Trap | What we do |
|---|---|
| Nets are numbers up to KiCad 9 and names from KiCad 10 | `_Nets.name()` handles both; quotes tell them apart |
| Y points down, so a positive angle turns anticlockwise *on screen* | `geometry.rotate()` has the sign flipped |
| A pad's position is relative to its footprint, but its angle is not | `_pad()` rotates only the position |

## 3. Holes in zones

KiCad stores a filled zone as one line with no list of holes. It cuts a zero-width slit from the
outer edge to each hole, so one line can trace everything. Geometry libraries call that shape
invalid.

`polygon_from_ring()` repairs it. To be sure the repair kept the right copper, it compares areas.
The shoelace formula on the original line already gives "outer minus holes", because each hole is
traced the opposite way round.

**Example:** a 10 x 10 square with a 2 x 2 hole gives 100 − 4 = 96, before and after.

## 4. The check, step by step

1. Pick the fast nets: first from your settings, then from names.
2. For each one, find the nearest layer above and below that is at least 30 % ground or power.
3. `track line − ground copper = uncovered pieces`. This is one shapely `difference` call.
4. Remove the last 1 mm at the net's own pads and vias.
5. Cut the hole along the track and measure how far it reaches on each side. The detour is twice
   the smaller side.
6. Drop it if the detour is under 3 mm and the run is under 5 mm.
7. Join gaps that are close together, because one slot is one mistake.

**Why 3 mm?** Going around a round hole never costs more than about its own diameter. The
clearance hole of a normal via is 1.8 mm across, and of a 2 mm pin 3 mm. So one number removes
all of these false alarms. But when header pins stand close together their holes merge into a
long slot, and then the detour really is long, so it is reported.

## 5. Design choices worth defending

- **Three answers, not two.** "Not checked" is separate from "no findings". If zones are not
  filled, the file has no copper to check, and saying "pass" would be a lie.
- **Confidence is separate from severity.** Severity: how big is the gap? Confidence: how sure are
  we that this net is fast? A net name is only a hint, so it never gives high confidence.
- **The test boards have answers you can check by hand.** The sums are in the test comments, so
  a test can be wrong and get caught. One was: 235.5 mm had been rounded down instead of up.
- **Pictures caught what tests did not.** Drawing each finding on a real board showed that the
  tool blamed "another track" for places that simply had no copper.

## 6. What it does not know

- It measures from the track's centre line, not its edges.
- It does not check that ground copper is actually connected to the rest of ground.
- It does not check for a ground via next to a signal via where a signal changes layers.
- The detour is a geometric estimate, not a field simulation. Real current spreads out.
- Rounded and custom pads are treated as rectangles.

## 7. The interactive page

- **One session, two ways in.** `session.py` holds the open board and answers four questions: open, check, report,
  settings. On your computer a small server passes the questions on. On the web, the same Python code runs in the browser.
- **The way back.** The hole is cut along the track, as in the check. The page then draws the shape a tight string takes
  around the shorter side. It is a sketch. The number still comes from the check.
- **Trying a repair.** Freed area = the old track (or pads) grown by the clearance. New copper = freed area − everything
  that must be kept clear, and strips thinner than the zone's minimum width are removed.
  **Test:** refilling every test board with its own clearance must change no finding. Both repairs on the demo board must
  give the same answer as the board that was really repaired.
- **Worked example.** Header pads of 1.7 mm stand 2.54 mm apart, so 0.84 mm is free. Copper must be at least 0.25 mm
  wide. It fits while the clearance is at most (0.84 − 0.25) / 2 = 0.295 mm.
- **Why the server needs a secret.** Any web page you visit can send requests to your own computer. So the server
  listens on 127.0.0.1 only, checks the host name, and wants a random key that only our page was given.

## 8. Supply tracks: heat and voltage drop

**The question.** A chip takes 2 A through a 0.3 mm track. Does the track get hot, and does enough voltage arrive?

**Heat, worked example.** IPC-2221 says I = k x dT^0.44 x A^0.725, with k = 0.048 on an outer layer, 0.024 on an inner
one, and the copper area A in square mil.

1. For 2 A and 10 °C: A = (2 / (0.048 x 10^0.44))^(1/0.725) = 42.4 square mil.
2. 1 oz copper is 1.378 mil thick, so the width is 42.4 / 1.378 = 30.8 mil = 0.78 mm.
3. A 0.3 mm track has 16.3 square mil. Turned round, the formula gives about 50 °C.

The common mistake is to stop after step 1 and call 42.4 the width.

**Voltage, worked example.** Copper of 35 µm has 1.72e-8 / 35e-6 = 0.49 mohm for one square, whatever the size of the
square. A 47.2 mm long, 0.3 mm wide track is 157 squares, so 77 mohm. At 2 A it loses 155 mV, which is 3.1 % of 5 V.

**Which current is in which track?** That is the hard part. Charging every track of the net with the full 2 A would
report every thin branch. So `network.py` builds a circuit from the copper:

- A piece of track between two joints is a resistor. A via is one too: a thin copper tube.
- A zone is cut into small squares. Neighbouring squares are joined by a resistor of 0.49 mohm.
- A pad joins everything that touches it.
- The source is held at 0 V, and each load takes its current out.

Kirchhoff's current law gives one equation for every joint. On a big board that is about 60,000 of them. They are solved by
**conjugate gradient**: start with a guess, see how wrong each joint is, and correct along a direction that does not
spoil the earlier corrections. It never needs the whole matrix in memory.

**Why a range?** Warm copper resists more (0.39 % per °C), and finished copper can be thinner than ordered. The low number
is a 20 °C board with full copper. The high one is 60 °C and 20 % thinner: 1.157 / 0.8 = 1.45 times as much. If only the
high number is over the limit, the finding says "may".

**What went wrong first, and how it showed.**

- Tracks were joined only where centre lines met. Real copper also touches at its edges.
- Zones were a grid of points. With points 0.6 mm apart, the 0.5 mm spokes that hold a pin in a plane fell in between.
  Now each square keeps the exact shape of its copper.
- A second method (merge all shapes, see which pins end up on one island) disagreed on 5 of 1021 nets, all of them in zones.
  After the change to exact squares: 0.
- The collision check of "make it wider" found a short in our own practice board. There is a test for that now.

**What it does not know.** The way back through ground, the current limit of vias, and how a chip shares its current
between its pins (equal parts are assumed). Nobody has measured these results on a real board.
