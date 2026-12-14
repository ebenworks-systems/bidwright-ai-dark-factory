#!/bin/bash
# EBE-20418: record the BAND Desktop display (:97) while a factory run is on.
#   record.sh start NAME   starts ffmpeg in the background, writes ~/.local/share/ew-bidwright/factory/rec/NAME.mp4
#   record.sh stop         stops it cleanly so the file is playable
#   record.sh status       says whether it runs and how big the file is
# Low load on purpose: 4 fps, ultrafast x264, nice 19. The Desktop shows text, so the file stays small.
D=${FACTORY_HOME}/factory/rec
mkdir -p "$D"
case "$1" in
  start)
    NAME=${2:?name}
    if [ -s "$D/ffmpeg.pid" ] && kill -0 "$(cat "$D/ffmpeg.pid")" 2>/dev/null; then echo "already recording: $(cat "$D/current")"; exit 0; fi
    echo "$NAME" > "$D/current"
    (setsid nohup nice -n 19 ffmpeg -y -loglevel error -f x11grab -framerate 4 -video_size 1600x900 -i :97 \
       -c:v libx264 -preset ultrafast -crf 30 -pix_fmt yuv420p -g 8 "$D/$NAME.mp4" > "$D/$NAME.log" 2>&1 & echo $! > "$D/ffmpeg.pid")
    sleep 2; kill -0 "$(cat "$D/ffmpeg.pid")" 2>/dev/null && echo "recording $D/$NAME.mp4" || { echo "ffmpeg did not start"; cat "$D/$NAME.log"; exit 1; }
    ;;
  stop)
    if [ -s "$D/ffmpeg.pid" ] && kill -0 "$(cat "$D/ffmpeg.pid")" 2>/dev/null; then
      kill -INT "$(cat "$D/ffmpeg.pid")"; for i in $(seq 1 20); do kill -0 "$(cat "$D/ffmpeg.pid")" 2>/dev/null || break; sleep 1; done
      echo "stopped $(cat "$D/current")"; rm -f "$D/ffmpeg.pid"
    else echo "not recording"; fi
    ;;
  status)
    if [ -s "$D/ffmpeg.pid" ] && kill -0 "$(cat "$D/ffmpeg.pid")" 2>/dev/null; then
      N=$(cat "$D/current"); echo "recording $N: $(du -h "$D/$N.mp4" | cut -f1)"
    else echo "not recording"; fi
    ;;
  *) echo "usage: record.sh start NAME | stop | status"; exit 2;;
esac
