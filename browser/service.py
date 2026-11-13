"""Grove's browser service: a headless Chromium inside its own container, used over HTTP.

Two ways to use it:
- POST /render opens a page once in a fresh browser and returns its HTML (for reading).
- Sessions keep one tab open across steps, so Grove can open a page, then click and type:
  each snapshot numbers the page's links, buttons, and fields, and Grove refers to them by
  number. A screenshot with a red box around an element shows the owner what Grove wants
  to use, before they approve it.

Safety, on purpose:
- it runs in Docker, so a bad page cannot reach the owner's files;
- every session or render has its own browser context, so no cookies or logins leak between;
- requests to private or local addresses are blocked, so a page cannot use the browser to
  reach Grove's API, the database, or the home network;
- password fields are never typed into: credentials are not the model's business.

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
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Path, Request, Response
from playwright.async_api import Browser, BrowserContext, Locator, Page, Route, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, Field, HttpUrl

PAGE_TIMEOUT_MS = 20_000
ACTION_TIMEOUT_MS = 10_000
# After "load", many sites still draw content with JavaScript for a moment.
SETTLE_TIME_MS = 1_500
MAX_HTML_CHARACTERS = 2_000_000
MAX_TEXT_CHARACTERS = 20_000
# Chromium uses a lot of memory per page; more at once could crash the container.
MAX_PAGES_AT_ONCE = 3
MAX_SESSIONS = 3
# A session waiting for the owner's approval stays open this long without use.
SESSION_IDLE_SECONDS = 30 * 60
CLEANUP_INTERVAL_SECONDS = 60
MAX_ELEMENTS = 120
MAX_LABEL_CHARACTERS = 80
MAX_BLOCKED_URLS_REPORTED = 10
MILLISECONDS_PER_SECOND = 1000
VIEWPORT = {"width": 1280, "height": 900}
NETWORK_SCHEMES = {"http", "https"}
SESSION_NAME_PATTERN = r"^[A-Za-z0-9_-]{1,100}$"
PRIVATE_ADDRESS_MESSAGE = "Only public http(s) addresses can be opened."
NO_SESSION_MESSAGE = "No page is open for this run. Open one first with browser_open."
PASSWORD_MESSAGE = "Grove never types into password fields."
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
HIGHLIGHT_STYLE = "4px solid red"

# What an element says, in the same order of attributes the element list uses.
LABEL_EXPRESSION = (
    "(element.getAttribute('aria-label') || element.innerText || "
    "element.getAttribute('placeholder') || element.value || element.getAttribute('title') || "
    "element.getAttribute('name') || '').replace(/[\\s]+/g, ' ').trim()"
)
READ_LABEL_SCRIPT = f"(element) => {LABEL_EXPRESSION}"
# Numbers every visible link, button, and field, and returns what each one is. The numbers
# are written onto the elements (data-grove-id), so a later click finds the same element.
LIST_ELEMENTS_SCRIPT = (
    "([maxElements, maxLabel]) => {"
    " document.querySelectorAll('[data-grove-id]')"
    "   .forEach(e => e.removeAttribute('data-grove-id'));"
    " const selector = 'a[href], button, input:not([type=hidden]), textarea, select, ' +"
    "   '[role=button], [role=link], [role=tab], [role=menuitem], [contenteditable=true]';"
    # Fields first (search boxes matter most), then the page's main content, then the rest
    # (menus, footers), so a long list of menu links does not push the useful ones out.
    " const main = document.querySelector('main, [role=main], #content, article');"
    " const groups = [document.querySelectorAll('input:not([type=hidden]), textarea, select'),"
    "   main ? main.querySelectorAll(selector) : [], document.querySelectorAll(selector)];"
    " const seen = new Set();"
    " const ordered = [];"
    " for (const group of groups) for (const element of group)"
    "   if (!seen.has(element)) { seen.add(element); ordered.push(element); }"
    " const found = [];"
    " for (const element of ordered) {"
    "   const box = element.getBoundingClientRect();"
    "   if (box.width === 0 || box.height === 0) continue;"
    "   if (window.getComputedStyle(element).visibility === 'hidden') continue;"
    f"  const label = {LABEL_EXPRESSION}.slice(0, maxLabel);"
    "   if (!label) continue;"
    "   const number = found.length + 1;"
    "   element.setAttribute('data-grove-id', String(number));"
    "   const tag = element.tagName.toLowerCase();"
    "   const kind = tag === 'a' ? 'link' : (tag === 'input' || tag === 'textarea') ? 'field'"
    "     : tag === 'select' ? 'dropdown' : 'button';"
    "   found.push({number, kind, label, href: element.href || null,"
    "     input_type: element.getAttribute('type')});"
    "   if (found.length >= maxElements) break;"
    " }"
    " return found;"
    "}"
)

HIGHLIGHT_ID = "grove-highlight"
DRAW_HIGHLIGHT_SCRIPT = (
    "(element, border) => { const r = element.getBoundingClientRect();"
    f" const frame = document.createElement('div'); frame.id = '{HIGHLIGHT_ID}';"
    " Object.assign(frame.style, {position: 'fixed', left: (r.left - 6) + 'px',"
    " top: (r.top - 6) + 'px', width: (r.width + 12) + 'px', height: (r.height + 12) + 'px',"
    " border: border, borderRadius: '6px', boxSizing: 'border-box',"
    " zIndex: '2147483647', pointerEvents: 'none'});"
    " document.body.appendChild(frame); }"
)
REMOVE_HIGHLIGHT_SCRIPT = f"() => document.getElementById('{HIGHLIGHT_ID}')?.remove()"

logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
logger = logging.getLogger("grove.browser")


class RenderRequest(BaseModel):
    """A page Grove wants opened once."""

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


class OpenRequest(BaseModel):
    """A page to open in a session."""

    url: HttpUrl


class ElementRequest(BaseModel):
    """An element from the latest snapshot, and what Grove expects it to say."""

    element: int = Field(ge=1)
    # Checked before acting, so a page that changed meanwhile is not clicked blindly.
    label: str = Field(min_length=1)


class TypeRequest(ElementRequest):
    """Text to type into a field."""

    text: str = Field(max_length=2000)
    press_enter: bool = False


class PageElement(BaseModel):
    """One link, button, or field on the page, numbered for Grove to refer to."""

    number: int
    kind: str
    label: str
    href: str | None
    input_type: str | None


class PageSnapshot(BaseModel):
    """What a session's tab shows now: address, title, visible text, and numbered elements."""

    url: str
    title: str
    text: str
    elements: list[PageElement]


def elapsed_ms(started: float) -> int:
    """Milliseconds since `started` (a time.perf_counter() value)."""
    return round((time.perf_counter() - started) * MILLISECONDS_PER_SECOND)


async def is_public_url(url: str) -> bool:
    """True for http(s) URLs whose host only points to addresses on the public internet."""
    parts = urlsplit(url)
    if parts.scheme not in NETWORK_SCHEMES or not parts.hostname:
        return False
    try:
        addresses = await asyncio.get_running_loop().getaddrinfo(parts.hostname, None)
    except socket.gaierror:
        return False
    return all(ipaddress.ip_address(address[4][0]).is_global for address in addresses)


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


class Session:
    """One open tab Grove works in across several steps (one per agent run)."""

    def __init__(self, name: str, context: BrowserContext, page: Page) -> None:
        """Wrap a fresh context and its page."""
        self.name = name
        self.context = context
        self.page = page
        self.lock = asyncio.Lock()
        self.last_used = time.monotonic()


class Sessions:
    """The open sessions, closed when idle too long or when too many are open."""

    def __init__(self, browser: Browser) -> None:
        """Start with no sessions."""
        self._browser = browser
        self._sessions: dict[str, Session] = {}

    async def get_or_open(self, name: str) -> Session:
        """Return the named session, opening a new tab if there is none."""
        session = self._sessions.get(name)
        if session is None:
            await self._make_room()
            context = await self._browser.new_context(viewport=VIEWPORT)
            page = await context.new_page()
            await page.route("**/*", PageVisit().check_request)
            session = Session(name, context, page)
            self._sessions[name] = session
            logger.info("session_opened name=%s open_sessions=%d", name, len(self._sessions))
        session.last_used = time.monotonic()
        return session

    def get(self, name: str) -> Session:
        """Return an existing session, or fail with a message Grove can pass on."""
        session = self._sessions.get(name)
        if session is None:
            raise HTTPException(status_code=404, detail=NO_SESSION_MESSAGE)
        session.last_used = time.monotonic()
        return session

    async def close(self, name: str, reason: str) -> None:
        """Close one session if it is open."""
        session = self._sessions.pop(name, None)
        if session is not None:
            await session.context.close()
            logger.info("session_closed name=%s reason=%s", name, reason)

    async def close_idle(self) -> None:
        """Close sessions nobody used for a while."""
        cutoff = time.monotonic() - SESSION_IDLE_SECONDS
        idle = [name for name, session in self._sessions.items() if session.last_used < cutoff]
        for name in idle:
            await self.close(name, "idle")

    async def _make_room(self) -> None:
        """Close the least recently used session when the limit is reached."""
        if len(self._sessions) < MAX_SESSIONS:
            return
        oldest = min(self._sessions.values(), key=lambda session: session.last_used)
        await self.close(oldest.name, "too_many_sessions")


async def close_idle_sessions_forever(sessions: Sessions) -> None:
    """Every minute, close sessions that have been idle too long."""
    while True:
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
        await sessions.close_idle()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start Chromium once, and a background job that closes idle sessions."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        app.state.browser = browser
        app.state.page_slots = asyncio.Semaphore(MAX_PAGES_AT_ONCE)
        app.state.sessions = Sessions(browser)
        cleanup = asyncio.create_task(close_idle_sessions_forever(app.state.sessions))
        logger.info("browser_started chromium=%s", browser.version)
        yield
        cleanup.cancel()
        await browser.close()


app = FastAPI(title="Grove browser", lifespan=lifespan)
SessionName = Annotated[str, Path(pattern=SESSION_NAME_PATTERN)]


@app.get("/health")
async def health() -> dict[str, str]:
    """Say that the service is up."""
    return {"status": "ok"}


@asynccontextmanager
async def browser_errors(action: str) -> AsyncIterator[None]:
    """Turn Playwright failures into HTTP errors with a plain message for Grove."""
    try:
        yield
    except PlaywrightTimeoutError as error:
        logger.warning("timed_out action=%r", action)
        detail = f"The page took too long to {action}."
        raise HTTPException(status_code=504, detail=detail) from error
    except PlaywrightError as error:
        logger.warning("failed action=%r error=%s", action, error.message)
        detail = f"Could not {action}: {error.message}"
        raise HTTPException(status_code=502, detail=detail) from error


async def require_public(url: str) -> None:
    """Refuse addresses on the owner's machine or network."""
    if not await is_public_url(url):
        logger.warning("refused_private_address url=%s", url)
        raise HTTPException(status_code=400, detail=PRIVATE_ADDRESS_MESSAGE)


# --- one-off rendering (browse_page) ---------------------------------------------------------


@app.post("/render")
async def render(render_request: RenderRequest, request: Request) -> RenderedPage:
    """Open a page, let its JavaScript run, and return the resulting HTML."""
    url = str(render_request.url)
    await require_public(url)
    async with request.app.state.page_slots:
        context = await request.app.state.browser.new_context()
        try:
            async with browser_errors("open the page"):
                return await render_once(context, url)
        finally:
            await context.close()


async def render_once(context: BrowserContext, url: str) -> RenderedPage:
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


# --- sessions (browser_open, browser_click, browser_type) ------------------------------------


async def take_snapshot(page: Page) -> PageSnapshot:
    """Number the page's elements and read its visible text."""
    raw_elements = await page.evaluate(LIST_ELEMENTS_SCRIPT, [MAX_ELEMENTS, MAX_LABEL_CHARACTERS])
    text = await page.evaluate("() => document.body ? document.body.innerText : ''")
    snapshot = PageSnapshot(
        url=page.url,
        title=await page.title(),
        text=text[:MAX_TEXT_CHARACTERS],
        elements=[PageElement(**element) for element in raw_elements],
    )
    logger.info(
        "snapshot url=%s text_chars=%d elements=%d",
        snapshot.url,
        len(snapshot.text),
        len(snapshot.elements),
    )
    return snapshot


async def settle(page: Page) -> None:
    """Wait for whatever a click or Enter started (a new page, or scripts redrawing)."""
    try:
        await page.wait_for_load_state("load", timeout=PAGE_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        logger.info("page_still_loading url=%s", page.url)
    await page.wait_for_timeout(SETTLE_TIME_MS)


async def find_element(page: Page, element_request: ElementRequest) -> Locator:
    """Find a numbered element and check it still says what Grove expects."""
    number = element_request.element
    locator = page.locator(f'[data-grove-id="{number}"]')
    if await locator.count() == 0:
        detail = f"Element #{number} is gone. Look at the page again."
        raise HTTPException(status_code=404, detail=detail)
    actual = await locator.evaluate(READ_LABEL_SCRIPT)
    if element_request.label.strip().lower() not in actual.lower():
        logger.warning(
            "label_mismatch element=%d expected=%r actual=%r",
            number,
            element_request.label,
            actual[:MAX_LABEL_CHARACTERS],
        )
        detail = (
            f"Element #{number} now says {actual[:MAX_LABEL_CHARACTERS]!r}, not "
            f"{element_request.label!r}. The page changed; look at it again."
        )
        raise HTTPException(status_code=409, detail=detail)
    return locator


@app.post("/sessions/{name}/open")
async def open_in_session(
    name: SessionName, open_request: OpenRequest, request: Request
) -> PageSnapshot:
    """Open a page in the run's tab (creating the tab if needed) and snapshot it."""
    url = str(open_request.url)
    await require_public(url)
    session = await request.app.state.sessions.get_or_open(name)
    async with session.lock, browser_errors("open the page"):
        logger.info("session_open name=%s url=%s", name, url)
        await session.page.goto(url, timeout=PAGE_TIMEOUT_MS, wait_until="load")
        await session.page.wait_for_timeout(SETTLE_TIME_MS)
        return await take_snapshot(session.page)


@app.get("/sessions/{name}/snapshot")
async def snapshot_session(name: SessionName, request: Request) -> PageSnapshot:
    """Snapshot the run's tab as it is now."""
    session = request.app.state.sessions.get(name)
    async with session.lock, browser_errors("read the page"):
        return await take_snapshot(session.page)


@app.post("/sessions/{name}/click")
async def click(
    name: SessionName, element_request: ElementRequest, request: Request
) -> PageSnapshot:
    """Click a numbered element (after checking its label) and snapshot the result."""
    session = request.app.state.sessions.get(name)
    async with session.lock, browser_errors("click"):
        locator = await find_element(session.page, element_request)
        logger.info(
            "click name=%s element=%d label=%r",
            name,
            element_request.element,
            element_request.label,
        )
        # Links that open a new tab would leave the run's tab behind; keep them in this one.
        await locator.evaluate("(element) => element.removeAttribute('target')")
        await locator.click(timeout=ACTION_TIMEOUT_MS)
        await settle(session.page)
        return await take_snapshot(session.page)


@app.post("/sessions/{name}/type")
async def type_text(name: SessionName, type_request: TypeRequest, request: Request) -> PageSnapshot:
    """Type into a numbered field (never a password field) and snapshot the result."""
    session = request.app.state.sessions.get(name)
    async with session.lock, browser_errors("type"):
        locator = await find_element(session.page, type_request)
        if (await locator.get_attribute("type") or "").lower() == "password":
            logger.warning("refused_password_field name=%s element=%d", name, type_request.element)
            raise HTTPException(status_code=403, detail=PASSWORD_MESSAGE)
        logger.info(
            "type name=%s element=%d chars=%d enter=%s",
            name,
            type_request.element,
            len(type_request.text),
            type_request.press_enter,
        )
        await locator.fill(type_request.text, timeout=ACTION_TIMEOUT_MS)
        if type_request.press_enter:
            await locator.press("Enter", timeout=ACTION_TIMEOUT_MS)
        await settle(session.page)
        return await take_snapshot(session.page)


@app.post("/sessions/{name}/preview")
async def preview(name: SessionName, element_request: ElementRequest, request: Request) -> Response:
    """A screenshot with a red box around an element, so the owner sees what will be used."""
    session = request.app.state.sessions.get(name)
    async with session.lock, browser_errors("take a screenshot"):
        locator = await find_element(session.page, element_request)
        await locator.scroll_into_view_if_needed(timeout=ACTION_TIMEOUT_MS)
        # A separate frame on top of the page: a page's own styles cannot hide it.
        await locator.evaluate(DRAW_HIGHLIGHT_SCRIPT, HIGHLIGHT_STYLE)
        image = await session.page.screenshot(type="png")
        await session.page.evaluate(REMOVE_HIGHLIGHT_SCRIPT)
        logger.info(
            "preview name=%s element=%d bytes=%d", name, element_request.element, len(image)
        )
        return Response(content=image, media_type="image/png")


@app.delete("/sessions/{name}")
async def close_session(name: SessionName, request: Request) -> dict[str, str]:
    """Close the run's tab."""
    await request.app.state.sessions.close(name, "requested")
    return {"status": "closed"}
