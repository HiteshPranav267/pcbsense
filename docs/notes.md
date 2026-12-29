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

## 9. Capacitors at supply pins

**The question.** A chip does not take its current evenly. At every switching edge it wants a little more, within a few
nanoseconds. Who delivers it? The regulator is far away, and the track to it is a small inductor. An inductor resists a
quick change of current. So a small capacitor sits next to the pin and delivers the first burst. That is **decoupling**.

**Worked example.** The voltage lost across an inductor is V = L x dI/dt.

1. A 0.25 mm wide track, 1.6 mm above the ground plane, has about 0.2 x ln(8 x 1.6 / 0.25) = 0.79 nH per millimetre.
2. With 15 mm of it between pin and capacitor, L = 12 nH.
3. The chip wants 100 mA more within 2 ns: V = 12 nH x 0.1 A / 2 ns = 0.6 V. A 3.3 V chip will not like that.
4. With 3 mm it is 0.12 V.

With ground only 0.1 mm below, as on many 4-layer boards, it is about a third. So the report gives a range.

**Where the 6 mm come from.** Microchip's layout guide for its controllers: "no greater than 0.25 inch (6 mm)"
([source](https://onlinedocs.microchip.com/oxy/GUID-1D0144A3-6E9C-49D4-850F-2F7000F00CDF-en-US-8/GUID-71E742B2-6F76-4E03-8CBC-F4DB94ED0311.html)).
It is a rule of thumb, not a law. A slow op amp can live with more.

**Along the copper, not through the air.** On a real board a pin was 1.8 mm from its capacitor, but the track went around
another part and was 7.1 mm long. So `paths.py` looks for the shortest way through the copper with **Dijkstra's
algorithm**: start at the pin, always go on from the joint that is nearest so far, and stop at the first capacitor.
It uses the same joints as the resistor network of section 8, with lengths instead of ohms.

**Why a copper area counts a tenth.** Current spreads out in it, so its inductance is much lower. By the usual formulas a
millimetre there is between 1/4 and 1/100 of a millimetre of track, depending on its width and on how close ground is
([Altium has an example](https://resources.altium.com/p/when-does-decoupling-capacitor-location-matter-pcb)). One tenth
lies between them. It is a choice, not a measurement.

**Which pins, which capacitors.**

- Supply pins come from the schematic symbol ("power input"). If the file only has pin names such as VCC, they are used
  for U and IC parts, with less confidence.
- A capacitor counts if it is fitted, sits between this net and ground, and has 10 nF to 22 µF. If its value cannot be
  read, it gets the benefit of the doubt.
- One finding for each chip and net, not one for each pin.

**What went wrong first.** "Ground" was only GND. A battery chip has its own ground, BAT-, and its capacitor goes there.
Now a pin named VSS or GND decides what ground is for that chip. But an op amp between +12 V and -12 V has a VSS pin that
really is a supply. If the net's name starts with a minus sign, it counts as one.

**What it does not know.** How many capacitors the chip wants, the way from the capacitor to ground, and copper inside
pads, which is counted as no length.

## 10. The board in 3D

**Why.** The return current flows on another layer than the signal. From above, both lie on top of each other, and you
cannot see that they form a loop. Pull the layers apart, and the loop is there.

**From millimetres to pixels, worked example.** The camera looks straight down from 40 mm. A point lies 10 mm to the right
of the middle.

1. The lens is 32 degrees high, which gives a factor of 1 / tan(16°) = 3.487.
2. Dividing by the distance: 3.487 x 10 / 40 = 0.872. So the point is 87 % of the way from the middle to the edge.
3. In a picture 200 pixels wide, that is 100 + 87.2 = pixel 187.
4. From 80 mm it would be 0.436, half as much. Far things look small, and that division is all there is to perspective.

Before that, the board is turned and moved. Each of these steps is a 4 x 4 matrix. They are multiplied once, and the graphics
chip does the rest for every corner. `camera.js` has this maths, and `tests/camera.test.mjs` checks it against such sums.

**Tapping a track** is the same the other way round. A pixel is not a point but a line of sight. Where it meets the height
of a layer, there is one point: two equations with two unknowns. Every layer is tried, and the closest track wins.

**Drawing the layers.** They are flat and parallel, so no clever sorting is needed: draw the farthest one first, and let
the near ones cover it. This is the painter's algorithm. Only the part blocks and the tubes in the holes, which have a front and
a back, compare distances for each pixel.

**Filling copper with holes.** A graphics chip can only draw triangles, and a ground plane with 500 holes is not one.
The trick: for each ring, draw triangles from its first corner to all its edges, but only into an invisible picture where every triangle
flips a bit. A pixel in the copper is flipped an odd number of times, a pixel in a hole an even number. Then paint a
rectangle wherever the bit is on.

**Why no library.** three.js would do this too, but it is larger than all of our own JavaScript. `solid.js` is one file that can be read
from top to bottom.

**What went wrong first.** In the first version the return current started when the signal had arrived. That is a common
picture, and it is wrong: the return current flows under the signal from the first moment, and the loop is closed at the front
of the signal. Now a table gives, for every place of the signal, the place of the return current below it.

**What is not real.**

- The height of the parts. The file links to 3D models but does not contain them, so the blocks have a height that looks right.
- The distance of the layers, unless the slider is on the left. Then the depths come from the board's stackup. Without
  one, the layers share the thickness of the board equally.
- The speed of the current. A signal crosses this board in about a third of a nanosecond, and here it takes 2.6 seconds.
