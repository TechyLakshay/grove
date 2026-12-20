"""Keeps the web app private: the owner's password, login sessions, and browser protections.

- The password is stored only as an Argon2 hash (`uv run grove-web-password` makes it).
- A login gives the browser a random session token in an HttpOnly, SameSite=Strict cookie,
  which page scripts cannot read. Redis keeps only a SHA-256 fingerprint of each token, so
  even a copy of Redis can't be used to sign in. Sessions end after idle hours or days.
- Wrong passwords are counted; after a few, logins are refused for a while.
- Every changing request needs a custom header and a same-site origin (blocks other websites
  from sending requests with the owner's cookie), and every response gets strict headers.
"""

import getpass
import hashlib
import json
import secrets
import sys
import time
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, status
from pydantic import SecretStr
from redis.asyncio import Redis
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SESSION_COOKIE = "grove_session"
SESSION_KEY = "grove:web:session:{fingerprint}"
# Raised by "sign out everywhere": sessions made before the change stop working.
GENERATION_KEY = "grove:web:session-generation"
FAILURES_KEY = "grove:web:login-failures"
MAX_LOGIN_FAILURES = 5
LOGIN_BLOCK = timedelta(minutes=15)
TOKEN_BYTES = 32
MIN_PASSWORD_LENGTH = 12
CSRF_HEADER = "X-Grove-Request"
CSRF_VALUE = "1"
CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SAFE_FETCH_SITES = {"same-origin", "none"}
NOT_SIGNED_IN = "Not signed in."
NO_PASSWORD_YET = "No web password is set yet. Run `uv run grove-web-password` first."
WRONG_PASSWORD = "That password is not right."
TOO_MANY_TRIES = "Too many wrong passwords. Try again in 15 minutes."
CROSS_SITE_REFUSED = "Request refused: it did not come from Grove's own page."
# Only Grove's own files may run or load; nothing from other sites, no framing.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), geolocation=(), microphone=(self)",
    "cross-origin-opener-policy": "same-origin",
}
ENCODED_SECURITY_HEADERS = [
    (name.encode(), value.encode()) for name, value in SECURITY_HEADERS.items()
]
API_PATH_PREFIX = "/api/"


class PasswordNotSetError(Exception):
    """The owner has not set a web password yet."""


def fingerprint(token: str) -> str:
    """The SHA-256 of a session token: what Redis stores instead of the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


def as_text(value: bytes | str | None) -> str | None:
    """A Redis value as text (the client returns bytes)."""
    return value.decode() if isinstance(value, bytes) else value


class PasswordChecker:
    """Checks a typed password against the stored Argon2 hash."""

    def __init__(self, password_hash: SecretStr | None) -> None:
        """Use the hash from WEB_PASSWORD_HASH; None means no password is set yet."""
        self._hash = password_hash.get_secret_value() if password_hash else None
        self._hasher = PasswordHasher()

    @property
    def is_set(self) -> bool:
        """Whether the owner has set a password."""
        return self._hash is not None

    def matches(self, password: str) -> bool:
        """Whether the password is right; raises PasswordNotSetError when none is set."""
        if self._hash is None:
            raise PasswordNotSetError(NO_PASSWORD_YET)
        try:
            return self._hasher.verify(self._hash, password)
        except (VerificationError, InvalidHashError):
            return False


class SessionStore:
    """Login sessions in Redis, found by the fingerprint of the browser's token."""

    def __init__(self, redis: Redis, max_age: timedelta, idle_timeout: timedelta) -> None:
        """Sessions last at most `max_age`, and end sooner after `idle_timeout` unused."""
        self._redis = redis
        self._max_age = max_age
        self._idle_timeout = idle_timeout

    @property
    def max_age(self) -> timedelta:
        """How long a session lasts at most (also the cookie's lifetime)."""
        return self._max_age

    async def create(self) -> str:
        """Start a session and return its token (only ever sent to the browser's cookie)."""
        token = secrets.token_urlsafe(TOKEN_BYTES)
        record = {"created": time.time(), "generation": await self._generation()}
        await self._save(token, record)
        return token

    async def is_valid(self, token: str) -> bool:
        """Whether the token belongs to a live session; using it keeps it alive."""
        raw = as_text(await self._redis.get(SESSION_KEY.format(fingerprint=fingerprint(token))))
        if raw is None:
            return False
        record = json.loads(raw)
        too_old = time.time() - record["created"] > self._max_age.total_seconds()
        if too_old or record["generation"] != await self._generation():
            await self.end(token)
            return False
        await self._save(token, record)
        return True

    async def end(self, token: str) -> None:
        """End one session (sign out)."""
        await self._redis.delete(SESSION_KEY.format(fingerprint=fingerprint(token)))

    async def end_all(self) -> None:
        """End every session (sign out everywhere)."""
        await self._redis.set(GENERATION_KEY, str(await self._generation() + 1))

    async def _generation(self) -> int:
        """The current session generation; older sessions are no longer valid."""
        return int(as_text(await self._redis.get(GENERATION_KEY)) or 0)

    async def _save(self, token: str, record: dict[str, float | int]) -> None:
        """Write the session, restarting its idle timer."""
        key = SESSION_KEY.format(fingerprint=fingerprint(token))
        await self._redis.set(key, json.dumps(record), ex=self._idle_timeout)


class LoginLimiter:
    """Counts wrong passwords and blocks logins for a while after too many."""

    def __init__(self, redis: Redis) -> None:
        """Keep the count in Redis, so restarting Grove doesn't reset it."""
        self._redis = redis

    async def is_blocked(self) -> bool:
        """Whether logins are refused right now."""
        return await self._failures() >= MAX_LOGIN_FAILURES

    async def record_failure(self) -> None:
        """Count one wrong password; the count clears itself after the block time."""
        await self._redis.set(FAILURES_KEY, str(await self._failures() + 1), ex=LOGIN_BLOCK)

    async def reset(self) -> None:
        """Clear the count after a successful login."""
        await self._redis.delete(FAILURES_KEY)

    async def _failures(self) -> int:
        """Wrong passwords counted so far."""
        return int(as_text(await self._redis.get(FAILURES_KEY)) or 0)


class WebSecurity:
    """What the web routes need to check requests: sessions, the password, the limiter."""

    def __init__(
        self,
        sessions: SessionStore,
        passwords: PasswordChecker,
        limiter: LoginLimiter,
        secure_cookies: bool,
        allowed_origins: set[str] | None = None,
    ) -> None:
        """Keep the parts; `secure_cookies` sends the cookie over HTTPS only.

        `allowed_origins` are other addresses the app is opened from (e.g. through Tailscale).
        """
        self.sessions = sessions
        self.passwords = passwords
        self.limiter = limiter
        self.secure_cookies = secure_cookies
        self.allowed_origins = allowed_origins or set()


def get_web_security(request: Request) -> WebSecurity:
    """The web security services, created at startup."""
    return request.app.state.web_security


WebSecurityDependency = Annotated[WebSecurity, Depends(get_web_security)]


async def require_session(request: Request, security: WebSecurityDependency) -> None:
    """Refuse the request unless it carries a live session cookie."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token or not await security.sessions.is_valid(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=NOT_SIGNED_IN)


def check_same_site(request: Request, security: WebSecurityDependency) -> None:
    """Refuse changing requests that other websites could have sent with the owner's cookie."""
    if request.method not in CHANGING_METHODS:
        return
    # Browsers never let another site's page add a custom header without asking first.
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=CROSS_SITE_REFUSED)
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in SAFE_FETCH_SITES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=CROSS_SITE_REFUSED)
    origin = request.headers.get("origin")
    if origin is None:
        return
    own_origin = f"{request.url.scheme}://{request.url.netloc}"
    if origin != own_origin and origin.lower() not in security.allowed_origins:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=CROSS_SITE_REFUSED)


class SecurityHeadersMiddleware:
    """Adds strict browser security headers to every response; API answers are never cached."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Add the headers as the response starts (works for streamed replies too)."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = str(scope.get("path", "")).startswith(API_PATH_PREFIX)

        async def send_with_headers(message: Message) -> None:
            """Add the headers to the response's first message."""
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += ENCODED_SECURITY_HEADERS
                if is_api:
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


def make_password_hash() -> None:
    """`uv run grove-web-password`: ask for a password and print the line for .env."""
    password = getpass.getpass("New web password (at least 12 characters): ")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Too short: use at least {MIN_PASSWORD_LENGTH} characters.")
    if getpass.getpass("Type it again: ") != password:
        sys.exit("The two passwords are different. Nothing was changed.")
    password_hash = PasswordHasher().hash(password)
    # Single quotes keep the $ signs in the hash literal for both .env readers and Docker.
    print(
        "\nAdd this line to your .env file (replace any old WEB_PASSWORD_HASH line), then "
        f"restart Grove:\n\nWEB_PASSWORD_HASH='{password_hash}'\n"
    )
