#!/bin/bash
# EBE-20418: show the one room in BAND Desktop's full room view on its Chat tab, so the recording of a run shows the room and not the Home screen.
# Display :97 at 1600x900, Desktop on its Home screen with one room card. Checked on 16 Dec 2026: the banner's X, the card title, then "Open room".
export DISPLAY=:97
click() { xdotool mousemove $1 $2; sleep 0.6; xdotool click 1; }
xdotool search --name '^Band$' | head -1 | while read w; do xdotool windowmove $w 0 0; done
click 28 66; sleep 3           # Home
click 1053 23; sleep 2         # the banner's X (a click on empty space when the banner is gone)
click 146 282; sleep 6         # the room card's title: opens the right-hand panel
click 1516 18; sleep 7         # Open room: the full room view
click 497 21; sleep 2          # the Chat tab
ffmpeg -y -loglevel error -f x11grab -video_size 1600x900 -i :97 -frames:v 1 -vf scale=800:-1 ${FACTORY_HOME}/factory/logs/open-room.png
