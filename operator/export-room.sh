#!/bin/bash
# EBE-20418: download the full transcript of the room that BAND Desktop shows (full room view open) as JSON.   export-room.sh OUT.json
# Clicks Room actions (the three dots), Download, Full transcript, then types the path into the save dialog. Display :97, 1600x900.
export DISPLAY=:97
OUT=${1:?output path}
xdotool mousemove 1568 21 click 1; sleep 2
xdotool mousemove 1454 240 click 1; sleep 2
xdotool mousemove 1220 240 click 1; sleep 4
W=$(xdotool search --name 'Save' | head -1)
[ -n "$W" ] || { echo "no save dialog"; exit 1; }
xdotool windowfocus $W; sleep 1; xdotool key ctrl+a; xdotool type --delay 20 "$OUT"; sleep 1; xdotool key Return; sleep 4
[ -s "$OUT" ] && echo "saved $OUT ($(stat -c %s "$OUT") bytes)" || { echo "not saved"; exit 1; }
