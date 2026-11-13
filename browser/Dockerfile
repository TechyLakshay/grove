# Grove's browser service: a headless Chromium behind a small HTTP API (see service.py), plus
# the owner's signed-in browser on a virtual screen they can watch at http://localhost:6080.
# The Playwright image has Python, Chromium, and its system libraries. The version is pinned
# because Playwright publishes no "latest" tag.
FROM mcr.microsoft.com/playwright/python:v1.65.1-noble

# Virtual screen (Xvfb), screen sharing (x11vnc), and the in-browser viewer (noVNC).
RUN apt-get update \
    && apt-get install -y --no-install-recommends xvfb x11vnc novnc websockify \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s vnc.html /usr/share/novnc/index.html

# The Python package must match the image version, so it finds the Chromium already installed.
# Ubuntu marks its Python as system-managed; this container exists only for this service.
# websockify (above) brought Ubuntu's older typing_extensions, which pip cannot replace, so pip
# installs its own newer copy next to it (it takes precedence) before the rest.
RUN python3 -m pip install --no-cache-dir --break-system-packages --ignore-installed \
        typing_extensions \
    && python3 -m pip install --no-cache-dir --break-system-packages \
        "playwright==1.65.1" "fastapi==0.162.0" "uvicorn==0.54.0"

# The owner's browser profile (their logins) lives here, in a Docker volume.
RUN mkdir -p /profiles && chown pwuser:pwuser /profiles

WORKDIR /app
COPY service.py start.sh ./
RUN chmod +x start.sh

# The image's built-in non-root user, so a browser exploit does not get root in the container.
USER pwuser
ENV DISPLAY=:99
EXPOSE 3010 6080
CMD ["./start.sh"]
