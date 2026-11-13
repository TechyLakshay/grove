# Grove's browser service: a headless Chromium behind a small HTTP API (see service.py).
# The Playwright image has Python, Chromium, and its system libraries. The version is pinned
# because Playwright publishes no "latest" tag.
FROM mcr.microsoft.com/playwright/python:v1.65.1-noble

# The Python package must match the image version, so it finds the Chromium already installed.
# Ubuntu marks its Python as system-managed; this container exists only for this service.
RUN python3 -m pip install --no-cache-dir --break-system-packages \
    "playwright==1.65.1" "fastapi==0.162.0" "uvicorn==0.54.0"

WORKDIR /app
COPY service.py .

# The image's built-in non-root user, so a browser exploit does not get root in the container.
USER pwuser
EXPOSE 3010
CMD ["python3", "-m", "uvicorn", "service:app", "--host", "0.0.0.0", "--port", "3010"]
