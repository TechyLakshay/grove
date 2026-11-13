"""Grove's browser service: renders web pages in a headless Chromium inside its own container.

Grove calls it over HTTP for pages that need JavaScript. It is kept apart from Grove on purpose:
- it runs in Docker, so a bad page cannot reach the owner's files;
- every request gets a fresh browser context, so no cookies or logins carry over;
- requests to private or local addresses are blocked, so a page cannot use the browser to
  reach Grove's API, the database, or the home network.

Each step is logged; watch it with: docker compose logs -f browser
Run inside the container with: uvicorn service:app --host 0.0.0.0 --port 3010
"""

import asyncio
import ipaddress
import logging
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from playwright.async_api import BrowserContext, Route, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, HttpUrl

PAGE_TIMEOUT_MS = 20_000
# After "load", many sites still draw content with JavaScript for a moment.
SETTLE_TIME_MS = 1_500
MAX_HTML_CHARACTERS = 2_000_000
# Chromium uses a lot of memory per page; more at once could crash the container.
MAX_PAGES_AT_ONCE = 3
# Enough to see what was blocked without sending back hundreds of tracker URLs.
MAX_BLOCKED_URLS_REPORTED = 10
MILLISECONDS_PER_SECOND = 1000
NETWORK_SCHEMES = {"http", "https"}
PRIVATE_ADDRESS_MESSAGE = "Only public http(s) addresses can be opened."
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"

logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
logger = logging.getLogger("grove.browser")


class RenderRequest(BaseModel):
    """A page Grove wants opened."""

    url: HttpUrl


class RenderedPage(BaseModel):
    """The page after its JavaScript ran, plus what the browser did to get it."""

    final_url: str
    title: str
    html: str
    # The HTTP status of the page itself, e.g. 200; None if the server sent none.
    status: int | None
    requests_made: int
    blocked_urls: list[str]
    load_ms: int


def elapsed_ms(started: float) -> int:
    """Milliseconds since `started` (a time.perf_counter() value)."""
    return round((time.perf_counter() - started) * MILLISECONDS_PER_SECOND)


async def is_public_host(host: str) -> bool:
    """True if every address the host name points to is on the public internet."""
    try:
        addresses = await asyncio.get_running_loop().getaddrinfo(host, None)
    except socket.gaierror:
        return False
    return all(ipaddress.ip_address(address[4][0]).is_global for address in addresses)


async def is_public_url(url: str) -> bool:
    """True for http(s) URLs whose host is on the public internet."""
    parts = urlsplit(url)
    if parts.scheme not in NETWORK_SCHEMES or not parts.hostname:
        return False
    return await is_public_host(parts.hostname)


class PageVisit:
    """Watches every request one page makes: counts them and blocks private addresses."""

    def __init__(self) -> None:
        """Start with nothing seen."""
        self.requests_made = 0
        self.blocked_urls: list[str] = []

    async def check_request(self, route: Route) -> None:
        """Let a page load public resources only; images or scripts on local ones are blocked."""
        url = route.request.url
        self.requests_made += 1
        # data: and blob: URLs never leave the browser, so they are safe.
        if urlsplit(url).scheme not in NETWORK_SCHEMES or await is_public_url(url):
            await route.continue_()
            return
        logger.warning("blocked_request url=%s", url)
        self.blocked_urls.append(url)
        await route.abort("blockedbyclient")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start Chromium once; each request opens its own short-lived context."""
    async with async_playwright() as playwright:
        app.state.browser = await playwright.chromium.launch()
        app.state.page_slots = asyncio.Semaphore(MAX_PAGES_AT_ONCE)
        logger.info("browser_started chromium=%s", app.state.browser.version)
        yield
        await app.state.browser.close()


app = FastAPI(title="Grove browser", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    """Say that the service is up."""
    return {"status": "ok"}


@app.post("/render")
async def render(render_request: RenderRequest, request: Request) -> RenderedPage:
    """Open a page, let its JavaScript run, and return the resulting HTML."""
    url = str(render_request.url)
    if not await is_public_url(url):
        logger.warning("refused_private_address url=%s", url)
        raise HTTPException(status_code=400, detail=PRIVATE_ADDRESS_MESSAGE)
    async with request.app.state.page_slots:
        context = await request.app.state.browser.new_context()
        try:
            return await open_page(context, url)
        except PlaywrightTimeoutError as error:
            logger.warning("page_timed_out url=%s limit_ms=%d", url, PAGE_TIMEOUT_MS)
            raise HTTPException(
                status_code=504, detail="The page took too long to load."
            ) from error
        except PlaywrightError as error:
            logger.warning("page_failed url=%s error=%s", url, error.message)
            detail = f"The page could not be opened: {error.message}"
            raise HTTPException(status_code=502, detail=detail) from error
        finally:
            await context.close()


async def open_page(context: BrowserContext, url: str) -> RenderedPage:
    """Load the page in a fresh context and read it once its scripts have run."""
    started = time.perf_counter()
    visit = PageVisit()
    page = await context.new_page()
    await page.route("**/*", visit.check_request)
    logger.info("page_opening url=%s", url)
    response = await page.goto(url, timeout=PAGE_TIMEOUT_MS, wait_until="load")
    status = response.status if response is not None else None
    logger.info("page_loaded status=%s load_ms=%d", status, elapsed_ms(started))
    await page.wait_for_timeout(SETTLE_TIME_MS)
    html = (await page.content())[:MAX_HTML_CHARACTERS]
    rendered = RenderedPage(
        final_url=page.url,
        title=await page.title(),
        html=html,
        status=status,
        requests_made=visit.requests_made,
        blocked_urls=visit.blocked_urls[:MAX_BLOCKED_URLS_REPORTED],
        load_ms=elapsed_ms(started),
    )
    logger.info(
        "page_rendered final_url=%s html_chars=%d requests=%d blocked=%d total_ms=%d",
        rendered.final_url,
        len(html),
        rendered.requests_made,
        len(visit.blocked_urls),
        rendered.load_ms,
    )
    return rendered
