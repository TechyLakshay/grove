"""Tests for remote MCP servers (OAuth sign-in, API tokens), with no real server or browser."""

import asyncio
from pathlib import Path

import httpx2
import pytest
from cryptography.fernet import Fernet
from mcp.client.auth import AuthorizationCodeResult
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import ValidationError

from grove.tools.mcp.connectors import (
    ConnectorConfig,
    ConnectorHub,
    ConnectorsConfig,
    ConnectorState,
)
from grove.tools.mcp.remote_login import (
    CALLBACK_PORT,
    REDIRECT_URI,
    SECRET_KEY_VARIABLE,
    LoginNeededError,
    client_metadata,
    parse_callback,
    signed_in_http_client,
    token_file,
    token_http_client,
    wait_for_callback,
)

SERVER_URL = "https://mcp.example.com/mcp"
# Nothing listens here, so connecting fails at once instead of reaching the internet.
UNREACHABLE_URL = "http://127.0.0.1:9/mcp"
FAKE_TOKEN = OAuthToken(access_token="fake-access", refresh_token="fake-refresh")


@pytest.fixture
def secret_key() -> str:
    """A fresh CONNECTOR_SECRET_KEY."""
    return Fernet.generate_key().decode()


def remote_connector(url: str = SERVER_URL) -> ConnectorConfig:
    """A remote connector that needs a sign-in."""
    return ConnectorConfig(url=url, auth="oauth", scopes=["read"])


async def test_tokens_and_registration_are_saved_encrypted(tmp_path: Path, secret_key: str) -> None:
    """Both survive a reload, and the file holds no readable token."""
    storage = token_file(tmp_path, "github", secret_key)
    client_info = OAuthClientInformationFull(client_id="grove-123", redirect_uris=[REDIRECT_URI])

    await storage.set_tokens(FAKE_TOKEN)
    await storage.set_client_info(client_info)
    reloaded = token_file(tmp_path, "github", secret_key)

    assert await reloaded.get_tokens() == FAKE_TOKEN
    assert (await reloaded.get_client_info()).client_id == "grove-123"
    assert b"fake-access" not in (tmp_path / "github_oauth.enc").read_bytes()


async def test_before_the_first_sign_in_there_is_nothing(tmp_path: Path, secret_key: str) -> None:
    """No file yet: no tokens, no registration."""
    storage = token_file(tmp_path, "notion", secret_key)

    assert not await storage.exists()
    assert await storage.get_tokens() is None
    assert await storage.get_client_info() is None


async def test_a_different_key_cannot_read_the_tokens(tmp_path: Path, secret_key: str) -> None:
    """A copied token file is useless without the key."""
    await token_file(tmp_path, "github", secret_key).set_tokens(FAKE_TOKEN)
    other_key = Fernet.generate_key().decode()

    with pytest.raises(LoginNeededError, match="sign in again"):
        await token_file(tmp_path, "github", other_key).get_tokens()


async def test_a_saved_token_is_sent_with_each_request(tmp_path: Path, secret_key: str) -> None:
    """The signed-in client adds "Authorization: Bearer <token>" by itself."""
    storage = token_file(tmp_path, "github", secret_key)
    await storage.set_tokens(FAKE_TOKEN)
    seen_headers: list[str | None] = []

    def server(request: httpx2.Request) -> httpx2.Response:
        seen_headers.append(request.headers.get("authorization"))
        return httpx2.Response(200, json={})

    client = signed_in_http_client("github", SERVER_URL, [], storage)
    client._transport = httpx2.MockTransport(server)  # noqa: SLF001 - no network in tests
    async with client:
        await client.post(SERVER_URL, json={})

    assert seen_headers == ["Bearer fake-access"]


async def test_when_the_login_is_gone_grove_never_opens_a_browser(
    tmp_path: Path, secret_key: str
) -> None:
    """A 401 with no usable token: Grove explains the sign-in command instead."""
    storage = token_file(tmp_path, "github", secret_key)
    await storage.set_tokens(OAuthToken(access_token="expired"))
    await storage.set_client_info(
        OAuthClientInformationFull(client_id="grove-123", redirect_uris=[REDIRECT_URI])
    )

    def server(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.startswith("/.well-known/"):
            return httpx2.Response(404)
        return httpx2.Response(401)

    client = signed_in_http_client("github", SERVER_URL, [], storage)
    client._transport = httpx2.MockTransport(server)  # noqa: SLF001
    async with client:
        with pytest.raises(LoginNeededError, match="uv run grove-connect github"):
            await client.post(SERVER_URL, json={})


@pytest.mark.parametrize(
    ("request_line", "expected"),
    [
        (
            "GET /callback?code=abc&state=xyz HTTP/1.1",
            AuthorizationCodeResult(code="abc", state="xyz"),
        ),
        ("GET /callback?error=access_denied HTTP/1.1", "Sign-in was refused: access_denied"),
        ("GET /callback?state=xyz HTTP/1.1", "The sign-in page sent no code."),
        ("GET /favicon.ico HTTP/1.1", "Wrong address."),
        ("", "The browser sent an unreadable request."),
    ],
)
def test_the_browser_redirect_is_read(request_line: str, expected: object) -> None:
    """The code and state come from the callback address; anything else is explained."""
    assert parse_callback(request_line) == expected


async def test_the_local_callback_page_catches_the_code() -> None:
    """The browser's redirect to localhost hands the code to the waiting sign-in."""
    waiting = asyncio.create_task(wait_for_callback())
    await asyncio.sleep(0.2)

    async with httpx2.AsyncClient() as browser:
        page = await browser.get(f"http://127.0.0.1:{CALLBACK_PORT}/callback?code=c1&state=s1")

    assert await waiting == AuthorizationCodeResult(code="c1", state="s1")
    assert "Grove is connected" in page.text


def test_oauth_is_only_for_remote_servers() -> None:
    """A local server (command) has no sign-in page."""
    with pytest.raises(ValidationError, match="only for remote servers"):
        ConnectorConfig(command="python", auth="oauth")


async def test_a_remote_connector_without_a_sign_in_is_skipped(
    tmp_path: Path, secret_key: str
) -> None:
    """No token file: the connector is marked failed with the fix, and Grove carries on."""
    config = ConnectorsConfig(connectors={"github": remote_connector()})

    async with ConnectorHub(config, {SECRET_KEY_VARIABLE: secret_key}, tmp_path) as hub:
        assert hub.states() == {"github": ConnectorState.FAILED}
        assert hub.tools() == []


async def test_a_remote_connector_needs_the_secret_key(tmp_path: Path) -> None:
    """Without CONNECTOR_SECRET_KEY the tokens can't be read, so it is skipped."""
    config = ConnectorsConfig(connectors={"github": remote_connector()})

    async with ConnectorHub(config, {}, tmp_path) as hub:
        assert hub.states() == {"github": ConnectorState.FAILED}


async def test_a_signed_in_connector_that_cannot_be_reached_is_skipped(
    tmp_path: Path, secret_key: str
) -> None:
    """With a token but no server answering, Grove logs it and carries on."""
    await token_file(tmp_path, "github", secret_key).set_tokens(FAKE_TOKEN)
    config = ConnectorsConfig(connectors={"github": remote_connector(UNREACHABLE_URL)})

    async with ConnectorHub(config, {SECRET_KEY_VARIABLE: secret_key}, tmp_path) as hub:
        assert hub.states() == {"github": ConnectorState.FAILED}


def test_grove_registers_as_a_public_client_without_a_secret() -> None:
    """No client secret: servers like Notion's refuse a secret sent two ways at once."""
    metadata = client_metadata(["read"])

    assert metadata.token_endpoint_auth_method == "none"
    assert metadata.scope == "read"


async def test_forgetting_deletes_the_saved_login(tmp_path: Path, secret_key: str) -> None:
    """A new sign-in starts from scratch, replacing a broken registration."""
    storage = token_file(tmp_path, "notion", secret_key)
    await storage.set_tokens(FAKE_TOKEN)

    await storage.forget()

    assert not await storage.exists()


def token_connector(url: str = SERVER_URL) -> ConnectorConfig:
    """A remote connector that takes an API token from .env, like GitHub's."""
    return ConnectorConfig(
        url=url,
        auth="token",
        token_env_var="GITHUB_TOKEN",
        headers={"X-MCP-Toolsets": "repos,issues"},
    )


async def test_an_api_token_and_extra_headers_are_sent_with_each_request() -> None:
    """The token goes in "Authorization: Bearer", next to the connector's own headers."""
    seen: list[tuple[str | None, str | None]] = []

    def server(request: httpx2.Request) -> httpx2.Response:
        seen.append((request.headers.get("authorization"), request.headers.get("x-mcp-toolsets")))
        return httpx2.Response(200, json={})

    client = token_http_client("fake-github-token", {"X-MCP-Toolsets": "repos,issues"})
    client._transport = httpx2.MockTransport(server)  # noqa: SLF001 - no network in tests
    async with client:
        await client.post(SERVER_URL, json={})

    assert seen == [("Bearer fake-github-token", "repos,issues")]


@pytest.mark.parametrize(
    "settings",
    [
        {"url": SERVER_URL, "auth": "token"},
        {"url": SERVER_URL, "token_env_var": "GITHUB_TOKEN"},
        {"command": "python", "auth": "token", "token_env_var": "GITHUB_TOKEN"},
        {"command": "python", "headers": {"X-MCP-Toolsets": "repos"}},
        {"url": SERVER_URL, "headers": {"authorization": "Bearer ghp_secret"}},
    ],
)
def test_token_settings_mistakes_are_refused(settings: dict[str, object]) -> None:
    """A token needs its .env name, is only for URLs, and never goes in the committed headers."""
    with pytest.raises(ValidationError):
        ConnectorConfig.model_validate(settings)


async def test_a_token_connector_without_its_token_is_skipped(tmp_path: Path) -> None:
    """No GITHUB_TOKEN in .env: the connector is marked failed and Grove carries on."""
    config = ConnectorsConfig(connectors={"github": token_connector()})

    async with ConnectorHub(config, {}, tmp_path) as hub:
        assert hub.states() == {"github": ConnectorState.FAILED}
        assert hub.tools() == []


async def test_a_token_connector_that_cannot_be_reached_is_skipped(tmp_path: Path) -> None:
    """With a token but no server answering, Grove logs it and carries on."""
    config = ConnectorsConfig(connectors={"github": token_connector(UNREACHABLE_URL)})

    async with ConnectorHub(config, {"GITHUB_TOKEN": "fake-github-token"}, tmp_path) as hub:
        assert hub.states() == {"github": ConnectorState.FAILED}
