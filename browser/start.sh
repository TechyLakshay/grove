#!/bin/sh
# Starts the virtual screen and its viewer, then the browser service.
set -e

# A virtual screen for the owner's signed-in browser (it runs visibly, so it can be watched).
Xvfb "$DISPLAY" -screen 0 1280x900x24 -nolisten tcp &

# x11vnc gives up if the screen is not there yet, so wait for Xvfb's socket first.
screen_socket="/tmp/.X11-unix/X${DISPLAY#:}"
for _ in $(seq 1 50); do
    [ -S "$screen_socket" ] && break
    sleep 0.1
done

# Shares the screen inside the container only; the viewer below is its one way in.
# Restarted if it ever stops, so the viewer never shows "cannot connect".
(
    while true; do
        x11vnc -display "$DISPLAY" -forever -shared -nopw -localhost -rfbport 5900 -quiet \
            >/dev/null 2>&1 || true
        sleep 1
    done
) &

# The viewer, opened in the owner's own browser at http://localhost:6080.
websockify --web /usr/share/novnc 6080 localhost:5900 >/dev/null 2>&1 &

exec python3 -m uvicorn service:app --host 0.0.0.0 --port 3010
