"""Sign-in (OAuth) for remote MCP servers, like GitHub's or Notion's.

The MCP SDK's OAuthClientProvider does the protocol: it finds the server's sign-in page,
registers Grove as an app there, and renews the access token when it expires. Grove adds:

- where the tokens live: one file per connector in grove_data/connectors/, encrypted with
  CONNECTOR_SECRET_KEY (the same key as the Google login), so a copied file alone is useless;
- the first sign-in: `uv run grove-connect <name>` opens the browser on the owner's laptop,
  catches the answer on http://localhost:8765/callback, and saves the token. On a server
  with no browser, copy that file over, like the Google token (docs/remote-connectors.md).

When Grove runs, it never opens a browser: a connector without a valid login is reported
as not connected, with the command to fix it.
"""

import asyncio
import json
import sys
import webbrowser
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import anyio
import httpx2
from cryptography.fernet import Fernet, InvalidToken
from mcp import Client
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

SECRET_KEY_VARIABLE = "CONNECTOR_SECRET_KEY"
TOKEN_FILE_PATTERN = "{name}_oauth.enc"
CLIENT_NAME = "Grove"
# Fixed, because the server remembers the exact address it may send the owner back to.
CALLBACK_PORT = 8765
CALLBACK_PATH = "/callback"
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}{CALLBACK_PATH}"
LOGIN_TIMEOUT_SECONDS = 300
# The MCP transports' own defaults: a server may keep a reply stream open for a while.
HTTP_TIMEOUT = httpx2.Timeout(30, read=300)
AUTHORIZATION_HEADER = "Authorization"
LOGIN_COMMAND = "uv run grove-connect {name}"
NOT_LOGGED_IN = (
    "the {name} connector needs a sign-in: run `" + LOGIN_COMMAND + "` on a computer with a "
    "browser (see docs/remote-connectors.md)"
)
CALLBACK_PAGE = (
    "<html><body style='font-family:sans-serif'><h2>{message}</h2>"
    "<p>You can close this tab and go back to the terminal.</p></body></html>"
)


class LoginNeededError(Exception):
    """A remote connector has no valid sign-in, and Grove can't open a browser to get one."""


class EncryptedTokenFile:
    """One connector's OAuth tokens and app registration, kept encrypted on disk."""

    def __init__(self, path: Path, secret_key: str) -> None:
        """Use the file at `path`, encrypted with the key from .env."""
        self._path = anyio.Path(path)
        self._fernet = Fernet(secret_key.encode())

    async def exists(self) -> bool:
        """Whether the owner has signed in at least once."""
        return await self._path.exists()

    async def forget(self) -> None:
        """Delete the saved login and registration, so the next sign-in starts fresh."""
        await self._path.unlink(missing_ok=True)

    async def get_tokens(self) -> OAuthToken | None:
        """The saved access and refresh tokens, if any."""
        saved = (await self._read()).get("tokens")
        return OAuthToken.model_validate(saved) if saved else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        """Save new tokens (after sign-in, or when the SDK renews them)."""
        await self._update("tokens", tokens.model_dump(mode="json", exclude_none=True))

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        """Grove's registration with the server's sign-in service, if any."""
        saved = (await self._read()).get("client_info")
        return OAuthClientInformationFull.model_validate(saved) if saved else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        """Save Grove's registration, so it is reused instead of registering again."""
        await self._update("client_info", client_info.model_dump(mode="json", exclude_none=True))

    async def _read(self) -> dict[str, object]:
        """Everything saved so far; empty before the first sign-in."""
        if not await self._path.exists():
            return {}
        try:
            return json.loads(self._fernet.decrypt(await self._path.read_bytes()))
        except InvalidToken as error:
            raise LoginNeededError(
                f"{self._path.name} can't be read with this {SECRET_KEY_VARIABLE}; sign in again"
            ) from error

    async def _update(self, key: str, value: object) -> None:
        """Change one entry; written to a temporary file first, then renamed."""
        saved = {**await self._read(), key: value}
        await self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        await temporary.write_bytes(self._fernet.encrypt(json.dumps(saved).encode()))
        await temporary.replace(self._path)


def token_file(folder: Path, name: str, secret_key: str) -> EncryptedTokenFile:
    """The token file of one connector."""
    return EncryptedTokenFile(folder / TOKEN_FILE_PATTERN.format(name=name), secret_key)


def client_metadata(scopes: list[str]) -> OAuthClientMetadata:
    """How Grove introduces itself when it registers with a server's sign-in service."""
    return OAuthClientMetadata(
        client_name=CLIENT_NAME,
        redirect_uris=[REDIRECT_URI],
        scope=" ".join(scopes) or None,
        # A public client: no client secret, the sign-in is protected by PKCE instead. Grove
        # runs on the owner's machine, so a secret couldn't be kept secret anyway; and with
        # one, the SDK sends it in a header plus the client ID in the body, which servers
        # like Notion's reject ("must not use multiple authentication methods").
        token_endpoint_auth_method="none",
    )


def signed_in_http_client(
    name: str,
    url: str,
    scopes: list[str],
    storage: EncryptedTokenFile,
    headers: Mapping[str, str] | None = None,
) -> httpx2.AsyncClient:
    """An HTTP client that adds the connector's access token and renews it when needed."""

    # While Grove runs it can't open a browser: if the saved login can't be renewed, explain.
    async def no_redirect(_authorization_url: str) -> None:
        """Refuse to start a browser sign-in."""
        raise LoginNeededError(NOT_LOGGED_IN.format(name=name))

    async def no_callback() -> AuthorizationCodeResult:
        """Refuse to wait for a browser sign-in."""
        raise LoginNeededError(NOT_LOGGED_IN.format(name=name))

    provider = OAuthClientProvider(
        server_url=url,
        client_metadata=client_metadata(scopes),
        storage=storage,
        redirect_handler=no_redirect,
        callback_handler=no_callback,
    )
    return httpx2.AsyncClient(auth=provider, headers=dict(headers or {}), timeout=HTTP_TIMEOUT)


def token_http_client(token: str | None, headers: Mapping[str, str]) -> httpx2.AsyncClient:
    """An HTTP client that sends the connector's API token (if any) and extra headers.

    For servers that take a token instead of a sign-in, e.g. GitHub's personal access token.
    The token is only put in this header: the model and the logs never see it.
    """
    all_headers = dict(headers)
    if token is not None:
        all_headers[AUTHORIZATION_HEADER] = f"Bearer {token}"
    return httpx2.AsyncClient(headers=all_headers, timeout=HTTP_TIMEOUT)


def parse_callback(request_line: str) -> AuthorizationCodeResult | str:
    """The code from the sign-in page's redirect ("GET /callback?code=..&state=.."), or why not."""
    parts = request_line.split()
    if len(parts) < 2:
        return "The browser sent an unreadable request."
    address = urlparse(parts[1])
    if address.path != CALLBACK_PATH:
        return "Wrong address."
    query = {key: values[0] for key, values in parse_qs(address.query).items()}
    if "error" in query:
        return f"Sign-in was refused: {query.get('error_description') or query['error']}"
    if "code" not in query:
        return "The sign-in page sent no code."
    return AuthorizationCodeResult(
        code=query["code"], state=query.get("state"), iss=query.get("iss")
    )


async def wait_for_callback() -> AuthorizationCodeResult:
    """Run a one-request web server on localhost and return the code the browser brings."""
    answer: asyncio.Future[AuthorizationCodeResult | str] = (
        asyncio.get_running_loop().create_future()
    )

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = (await reader.readline()).decode(errors="replace")
        result = parse_callback(request_line)
        message = "Grove is connected." if isinstance(result, AuthorizationCodeResult) else result
        body = CALLBACK_PAGE.format(message=message).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
            + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        await writer.drain()
        writer.close()
        if not answer.done() and (
            isinstance(result, AuthorizationCodeResult) or "refused" in result
        ):
            answer.set_result(result)

    server = await asyncio.start_server(handle, "127.0.0.1", CALLBACK_PORT)
    async with server:
        result = await asyncio.wait_for(answer, LOGIN_TIMEOUT_SECONDS)
    if isinstance(result, str):
        raise LoginNeededError(result)
    return result


async def open_sign_in_page(authorization_url: str) -> None:
    """Open the server's sign-in page in the owner's browser (and print it, just in case)."""
    print(f"Opening the sign-in page. If it doesn't open, visit:\n{authorization_url}\n")
    webbrowser.open(authorization_url)


async def sign_in(name: str, url: str, scopes: list[str], storage: EncryptedTokenFile) -> int:
    """Sign in to one remote server in the browser; returns how many tools it offers."""
    # A fresh registration each time: an old one may be broken or use outdated settings.
    await storage.forget()
    provider = OAuthClientProvider(
        server_url=url,
        client_metadata=client_metadata(scopes),
        storage=storage,
        redirect_handler=open_sign_in_page,
        callback_handler=wait_for_callback,
    )
    http_client = httpx2.AsyncClient(auth=provider, timeout=HTTP_TIMEOUT)
    # Connecting makes the server ask for a sign-in; the provider then runs the browser flow.
    async with http_client, Client(streamable_http_client(url, http_client=http_client)) as client:
        return len((await client.list_tools()).tools)


def login() -> None:
    """`uv run grove-connect <name>`: sign in to a remote connector from config/connectors.yaml."""
    # Imported here: the hub imports this module, and must not load settings or .env itself.
    from grove.core.config import load_environment, load_settings
    from grove.tools.mcp.connectors import CONNECTOR_FOLDER_NAME, load_connectors_config

    if len(sys.argv) != 2:
        sys.exit("Usage: uv run grove-connect <connector name from config/connectors.yaml>")
    name = sys.argv[1]
    settings = load_settings()
    config = load_connectors_config(settings.connectors_config_path).connectors.get(name)
    if config is None or config.url is None or config.auth != "oauth":
        sys.exit(f"'{name}' is not a remote connector with `auth: oauth` in connectors.yaml.")
    secret_key = load_environment().get(SECRET_KEY_VARIABLE)
    if not secret_key:
        sys.exit(
            f"Add this line to your .env file, then run this command again:\n\n"
            f"{SECRET_KEY_VARIABLE}={Fernet.generate_key().decode()}\n"
        )
    folder = settings.grove_data_path / CONNECTOR_FOLDER_NAME
    storage = token_file(folder, name, secret_key)
    tool_count = asyncio.run(sign_in(name, config.url, config.scopes, storage))
    print(
        f"{name} is connected ({tool_count} tools). Set `enabled: true` for it in "
        f"config/connectors.yaml and restart Grove. On a server, copy "
        f"{folder / TOKEN_FILE_PATTERN.format(name=name)} to the same place there."
    )
