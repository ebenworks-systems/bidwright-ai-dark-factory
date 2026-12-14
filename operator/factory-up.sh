#!/bin/bash
# Bring up the Dark Factory stack (EBE-20418) and say what is running. Safe to run again: it starts only what is missing.
# Pieces: virtual display :97, the key-holding gateway on 127.0.0.1:8787, the Band daemon, BAND Desktop (x86, under box64).
B=${FACTORY_HOME}
# The Band daemon and Desktop walk $HOME/.claude/projects (about 7 GB of the operator's own session transcripts, re-read every minute:
# 100 MB/s of disk and IO pressure 70 to 80% on the shared server, 14 Dec). They run with a private home that links
# .config .local .cache .docker .gitconfig .npm .nvm and has no .claude.
PRIVHOME=$B/home
REPO=${ENTRY_REPO}
export PATH=$B/band/bin:$B/opencode/node_modules/.bin:$PATH
export DISPLAY=:97 WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1 \
  WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1 LIBGL_ALWAYS_SOFTWARE=1 GDK_BACKEND=x11 NO_AT_BRIDGE=1

# the patched WebKit library looks for its helpers at this short path
[ -e /tmp/wkbx ] || ln -s $B/band/rootfs/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1 /tmp/wkbx

if [ ! -e /tmp/.X11-unix/X97 ]; then
  (setsid nohup Xvfb :97 -screen 0 1600x900x24 -nolisten tcp > $B/band/xvfb97.log 2>&1 &)
  sleep 2; echo "started display :97"
else echo "display :97 up"; fi

if ! ss -tln 2>/dev/null | grep -q ':8787 '; then
  (cd $REPO && setsid nohup secret-run AI-PROVIDERS NJERE_DARK_FACTORY__API_KEY GATEWAY_API_KEY \
     AI-PROVIDERS NJERE_DARK_FACTORY__BASE_URL GATEWAY_BASE_URL -- \
     python3 -I tools/gateway_proxy.py --port 8787 --cost-field cost_usd --null-temperature kimi --usage-log $B/factory/gateway-usage.jsonl --retry 5 --header x-njere-deadline-s:150 --capture-failures $B/factory/logs/failed-bodies --patience 10800 >> $B/factory/gateway-cost.log 2>&1 &)
  sleep 4; echo "started gateway on 8787 (log: $B/factory/gateway-cost.log)"
else echo "gateway :8787 up"; fi

if ! band daemon status 2>/dev/null | grep -q running; then
  (HOME=$PRIVHOME setsid nohup nice -n 10 band daemon run > $B/band/jamd-up.log 2>&1 &)
  sleep 12; echo "started band daemon"
else echo "band daemon up"; fi

if ! xdotool search --name '^Band$' >/dev/null 2>&1; then
  (HOME=$PRIVHOME setsid nohup band-desktop > $B/band/desktop-up.log 2>&1 &)
  for i in $(seq 1 30); do sleep 4; xdotool search --name '^Band$' >/dev/null 2>&1 && break; done
  echo "started BAND Desktop"
else echo "BAND Desktop window up"; fi
W=$(xdotool search --name '^Band$' | head -1)
[ -n "$W" ] && xdotool windowsize $W 1600 900 && xdotool windowmove $W 0 0
band list 2>&1 | head -6
