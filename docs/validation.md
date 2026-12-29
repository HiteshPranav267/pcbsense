# Results on real boards

Last run: 25 December 2026, PCBSense 0.1.0, default settings, no settings file.

The boards are the demo projects shipped with KiCad 10.0.9
([source](https://gitlab.com/kicad/code/kicad/-/tree/10.0.9/demos)). They are not copied into
this repository. KiCad's licence file puts everything in `demos/` under CC BY-SA 4.0. Where a
board has its own licence file, that one is listed.

## What was found

| Board | Layers | Fast track checked | Ground gaps | No plane | Notes | Licence |
|---|---|---|---|---|---|---|
| Jetson Thor baseboard | 10 | 15652 mm, 312 nets | 0 | 0 | 0 | Apache-2.0 |
| CM5 Minima | 6 | 1256 mm, 38 nets | 0 | 0 | 0 | CERN-OHL-S-2.0 |
| RoyalBlue54L Feather | 8 | 131 mm, 6 nets | 0 | 0 | 0 | CERN-OHL-P-2.0 |
| Tiny Tapeout demo | 4 | 594 mm, 10 nets | 0 | 0 | 0 | Apache-2.0 |
| ColdFire dev kit | 4 | 348 mm, 4 nets | 7 | 0 | 2 | CC BY-SA 4.0 |
| One Air Max | 4 | 113 mm, 4 nets | 2 | 0 | 0 | CC BY-SA 4.0 |
| PIC programmer | 2 | 222 mm, 2 nets | 4 | 1 | 0 | CC BY-SA 4.0 |
| StickHub | 2 | 214 mm, 16 nets | 6 | 0 | 0 | CC BY-NC-SA 4.0 with an exemption |
| interf_u | 2 | 17 mm, 1 net | 1 | 0 | 0 | CC BY-SA 4.0 |
| Sonde Xilinx | 2 | 32 mm, 2 nets | 0 | 1 | 0 | CC BY-SA 4.0 |
| complex_hierarchy, ecc83, multichannel_mixer | 2 | none | not checked | not checked | | CC BY-SA 4.0 |

The last three are audio and analog boards with no net names that look fast. PCBSense reports
"not checked" for them, not "passed".

## Were the findings right?

Claude (the AI model that wrote most of this code) looked at a drawing of each of the 20 ground
gaps. Nobody has measured these boards, and no signal-integrity engineer has reviewed the list.

| Judgement | Count | Which |
|---|---|---|
| Real gap, worth looking at | 11 | ColdFire 4, PIC 4, interf_u 1, One Air Max 1, StickHub 1 |
| Real gap, reported as low severity because ground runs beside the track | 6 | StickHub 5, One Air Max 1 |
| Real gap, but not worth acting on: a short stretch between header pins or vias | 3 | ColdFire |
| No gap there | 0 | |

"Real gap" means the copper is missing where the report says so. It does not mean the board
fails. Many of these boards work with slow signals that would not notice.

## Checking the zeros

A tool that finds nothing may simply be broken. For the four boards with no findings:

- A separate script tested points along the fast tracks against the raw zone outlines, without
  using shapely or PCBSense's copper code (every track, or every tenth on the Jetson board).
  Between about 92 and 99 % of points on each layer were over ground on the nearest ground plane.
  The exception is a 1.5 mm hop between two vias on In2 of the Tiny Tapeout board. It is all
  within 1 mm of those vias, so PCBSense skips it on purpose.
- With the pad and via escapes removed, no uncovered pieces were left on the CM5, Jetson and
  Tiny Tapeout boards. So the size limits did not hide anything there.

## Parser check

On all 13 boards, the area of every filled zone matched the area worked out directly from its
outline. Track ends were also compared with the pads they land on. The net names agreed every
time except for three pads on the Tiny Tapeout board, which are tiny (0.2 mm) pads that the file
itself marks as unconnected.

## False alarms fixed on the way

These boards were used while tuning the net-name rules, so they are not an independent test.

- `CLKMOD0` and `CLKMOD1` on the ColdFire board were taken for clocks. They are mode pins.
- `ETH_nLED_ACTIVITY` and `HDMI_PI.HOTPLUG` on the CM5 board were taken for fast data.
- `CLKLCA` on interf_u is a clock that was missed at first.

## Still missing

- Boards PCBSense was not tuned on, from student and hobby projects.
- A measured case: a board with a known gap, and a scope picture before and after the fix.
- A native KiCad 11 file. The demo files in 11.0.0-rc1 are still in the KiCad 10 format.

## Supply tracks (29 December 2026)

There is no list of findings here. The check needs the current of each part, and for these boards nobody has written it
down. Making up currents would only give made-up findings.

What could be checked is whether the copper is joined up correctly, because the current can only be right if that is:

- For 1021 nets on the 13 boards, the pins that the resistor network joins were compared with a second method that merges
  all copper shapes and does not use the network. Left out: nets with more than 60 pads, and on the Jetson board all nets
  that are not power. **They agree on all 1021.** An earlier version differed on 5, which is how two mistakes were found.
- Slanted strips of zone copper, at four angles and two widths, come out within 0.3 % of length over width.
- With test currents, the largest supply nets (up to about 68,000 resistors) are worked out in 2 to 6 seconds on a
  laptop. Opening the Jetson board in the browser took 22 seconds in one run and 41 in a later one on the same laptop.

Not done: a comparison with a commercial solver, and a measurement on a real board.

## Capacitors at supply pins (29 December 2026)

Default settings, same 13 boards. 206 supply pins of 118 chips were looked at. ecc83 was not checked, because its file
does not say which pins are supply pins.

| Board | Supply pins | No useful capacitor | Capacitor far away |
|---|---|---|---|
| Jetson Thor baseboard | 83 | 0 | 1 |
| ColdFire dev kit | 29 | 0 | 1 |
| One Air Max | 16 | 1 | 1 |
| CM5 Minima (partly checked: one supply comes through a 0 ohm resistor) | 15 | 0 | 0 |
| RoyalBlue54L Feather | 13 | 0 | 0 |
| StickHub | 12 | 0 | 0 |
| interf_u | 11 | 6 | 0 |
| Tiny Tapeout demo | 10 | 0 | 0 |
| complex_hierarchy | 5 | 3 | 2 |
| multichannel_mixer | 5 | 0 | 0 |
| PIC programmer | 5 | 2 | 3 |
| Sonde Xilinx | 2 | 0 | 1 |

**Were they right?** Claude judged them, as with the ground gaps. No engineer has reviewed the list and nobody has
measured these boards.

| Judgement | Count | Which |
|---|---|---|
| True and worth a look | 14 | interf_u 6 and PIC programmer 2 (logic chips and a regulator with 47 or 100 µF only), PIC programmer 3 and Sonde Xilinx 1 (19 to 50 mm of track), One Air Max 2 (both inputs of a power switch) |
| True, but probably harmless | 7 | complex_hierarchy 5 (four on slow LM358 op amps, one on a charge pump with 47 µF), ColdFire 1 (7.1 mm, just over the limit), Jetson 1 (a level shifter, 9.8 mm) |
| Not true | 0 | |

"True" means the copper and the parts are as the report says. It does not mean that the board fails.

**How this was checked**

- For the 12 "no useful capacitor" findings, a separate script read the text of the board file without PCBSense's
  parser and listed every capacitor on that net. It found the same: none on One Air Max's +5VUSB, and only 47 or 100 µF on
  the others.
- For the 9 "far away" findings, seven pins have no useful capacitor within 8 mm even in a straight line. The other two
  (ColdFire, Jetson) are 1.8 and 3.5 mm away in a straight line, and the drawings show the track going around other parts.
- For the pins that passed, the straight-line distance to a capacitor on the same net was measured. All 179 have one
  within 5.2 mm. So no pin passed only because copper areas count a tenth.
- The measured way was compared with the straight line for all 188 pins. On 23 pins it is more than 0.3 mm shorter, by up to 1.3 mm, which
  cannot be right for real copper. The reason is that copper inside pads and vias, and where two tracks overlap, counts
  as no length. A way of 7 mm can therefore pass as 6.

**False alarms fixed on the way.** The rules were changed after looking at these boards, so this is not an independent
test.

- One Air Max has a battery chip whose ground is `BAT-`. Its capacitor goes there and not to `GND`.
- On the CM5 board, a supply comes through a 0 ohm resistor with the capacitors on the other side. That is now a "not
  checked" note.

**Speed.** The check takes up to 1.8 seconds per board on a laptop. In the browser it added about 4 seconds to the Jetson
board: 45 instead of 41 seconds, measured one after the other.

## Gerber files (29 December 2026)

**The same boards both ways.** KiCad 10.0.9 exported all 13 demo boards to Gerber and drill files. Then the ground-gap check ran on the
`.kicad_pcb` file and on the export, with default settings.

| Export | Boards with the same findings |
|---|---|
| Gerber X2 | 13 of 13 |
| Gerber without names, with an IPC-D-356 netlist | 13 of 13 |
| The same, with all odd pads painted as areas (the option "disable aperture macros") | 12 of 13 |

"The same" means the same rules at the same places with the same lengths. The 13th board in the last row is StickHub: the same six
places are reported, but four of them with another length or for the other track of the pair. The netlist rounds
places to 0.0001 inch (2.5 µm), and there the pads come only from the netlist.

Three of the 13 boards have no fast nets, so for them the same finding is "not checked". The four boards with zero findings
also have zero here, with the same length of track checked (Jetson: 15652 mm on 312 nets).

**Files of other programs.** The [test files of gerbonara](https://gitlab.com/gerbolyze/gerbonara) contain exports from
Allegro, Altium, DipTrace, Eagle, EasyEDA, Fritzing, Fusion 360, gEDA, OrCAD, P-CAD, PADS, pcb-rnd, Siemens, Target 3001,
Upverter, Zuken and others. They are not copied into this repository.

- All but one set can be opened. The copper files of the last one (`world_clock_2`) are empty.
- One set (OrCAD) has inner layers named in two ways, so PCBSense asks for their order.
- Nearly all of them have no net names, so their first answer is "not checked" until somebody says which copper is ground.
- One set with names, a 10-layer Allegro board, was checked: 2341 mm on 88 nets, no findings. Nobody has looked at whether that is right.

So these sets show that the files can be read. They do not show that the findings on them are right.

**Speed.** The largest export (Jetson, 10 layers) takes 5 seconds to read. A 14-layer Altium set with 830,000 drawing steps takes 17 to 29
seconds.
