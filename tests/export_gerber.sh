#!/bin/sh
# Writes tests/gerber/*.zip from the boards in tests/boards, with a real KiCad. Needs Docker:
#
#   docker run --rm --user root -v ./tests:/tests kicad/kicad:10.0.9 sh /tests/export_gerber.sh
#
# x2-NAME.zip has the net names inside. plain-NAME.zip is what many programs write: no names
# in the Gerber files, but an IPC-D-356 netlist beside them.
set -e
cd /tests
mkdir -p gerber
for name in solid_plane slot_under_track slot_beside_track via_clearance_only no_plane \
            power_plane split_plane track_in_plane header_row pair_over_slot demo; do
  board=boards/$name.kicad_pcb
  layers=$(grep -oE '"(F|B|In[0-9]+)\.Cu"' $board | sort -u | tr -d '"' | tr '\n' ',')
  work=$(mktemp -d)
  mkdir $work/x2 $work/plain
  kicad-cli pcb export gerbers -l "${layers}Edge.Cuts" -o $work/x2/ $board
  kicad-cli pcb export drill --excellon-separate-th -o $work/x2/ $board
  kicad-cli pcb export gerbers --no-x2 --no-netlist -l "${layers}Edge.Cuts" -o $work/plain/ $board
  kicad-cli pcb export drill --excellon-units in -o $work/plain/ $board
  kicad-cli pcb export ipcd356 -o $work/plain/$name.d356 $board
  case $name in demo|slot_under_track) kinds='x2 plain';; *) kinds=x2;; esac
  for kind in $kinds; do
    python3 - $work/$kind gerber/$kind-$name.zip <<'P'
import pathlib, sys, zipfile
with zipfile.ZipFile(sys.argv[2], "w", zipfile.ZIP_DEFLATED) as out:
    for path in sorted(pathlib.Path(sys.argv[1]).iterdir()):
        out.write(path, path.name)
P
  done
done
