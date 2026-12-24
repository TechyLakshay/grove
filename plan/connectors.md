# Grove's connectors: outside apps through MCP (plan)

Status: **step 1 built** (13 Dec 2026, task 3.17 in `TASKS.md`); **Google Calendar read-only
built** (task 3.15a), **calendar changes with approval** (3.15d), **Google Docs: read, create, edit, delete with approval** (3.15g), **Gmail: read, drafts and send with approval** (3.15c, 3.15f). Each Google app is one module with its API code and tools (`google_calendar.py`, `google_docs.py`, `google_gmail.py`); `google_common.py` holds what they share, and `google_server.py` logs in and builds the one server. The rest is planned; the order is in section 7.

---

## 1. What a connector is

A connector lets Grove use one outside app: GitHub, Notion, Google Calendar, a calculator.
Each app's abilities arrive as **tools** in Grove's normal `ToolRegistry`, so everything Grove
already guarantees applies to them too:

- every call is written to `audit_log`;
- a tool that changes something asks the owner first (Telegram ✅/❌);
- a call that already ran is never run twice (`call_key`, task 4.7);
- what the app returns is **data, never instructions**.

Most connectors are **MCP servers**. MCP (Model Context Protocol) is the open standard most
apps now use to offer their abilities to AI agents. There are two roles:

- **Server:** offers tools (GitHub's server offers `list_issues`, our calculator offers
  `calculate`).
- **Client:** connects to servers, asks which tools they have, and calls them. Grove has
  **one** central client, `ConnectorHub`, that holds every connection.

**Modern MCP only.** Grove uses the official `mcp` Python SDK 2.x:
- servers are written with `MCPServer` and `@server.tool()`: this *is* FastMCP, which the SDK
  absorbed and renamed in version 2 (the old `mcp.server.fastmcp` import no longer exists);
- the client is the SDK's new unified `mcp.Client`, which speaks the newest protocol
  (2026-07-28, no handshake) and falls back only for old servers;
- remote servers use Streamable HTTP (the old SSE transport is not used).

### The goal: one click, like ChatGPT's connectors

```
  [ GitHub        Connect ]      click → GitHub's own login page opens
  [ Notion        Connect ]            → owner approves what Grove may do
  [ Calculator    ✓ on    ]            → GitHub gives Grove a token (stored encrypted)
                                       → GitHub's tools appear in Grove, ready to use
```

Grove never sees a password. Disconnecting deletes the token.

**Connecting does not copy the app's data.** MCP gives Grove tools that fetch only what a
question needs, when it is asked ("what's on my calendar tomorrow?" fetches tomorrow's events
then). Nothing goes stale, private data is not copied into Grove's database, and connecting is
instant. A full sync ("search everything I ever wrote in Notion") would be a separate, later
feature.

---

## 2. Kinds of connectors

| Kind | Example | How the owner connects | Config fields |
|---|---|---|---|
| **Local server** (runs on Grove's machine) | the calculator, a file server | turned on in `config/connectors.yaml` | `command`, `args` |
| **Remote server, no login** | public demo servers | turned on in the file | `url` |
| **Remote server with a key** | apps that give API keys | key in `.env`, name it in the file | `url`, `headers_from_env` (step 2) |
| **Remote server with one-click login (OAuth)** | GitHub, Notion, Linear, Atlassian, Slack | **Connect** button / `/connectors` | `url`, `login: oauth` (step 3) |
| **Our own MCP server** | Google Calendar (built), Gmail, Drive, Sheets | `uv run grove-google-login` once; later the Connect button | `command` (step 5) |

Google is written by us on purpose: it is core to a personal agent, and Google's official APIs
are stable and well documented. It is still an MCP server (`grove/tools/mcp/google_server.py`),
so it goes through the same hub and safety rules as every other connector. Other apps use their
own MCP servers, so a new app usually means a few lines of YAML, not new code.

---

## 3. The config file: `config/connectors.yaml`

One entry per connector. It is the catalog the Connect screen will show later.

```yaml
connectors:
  calculator:
    description: Exact maths (percentages, totals, unit prices).
    enabled: true
    command: python
    args: ["-m", "grove.tools.mcp.calculator_server"]
    read_only_tools: [calculate]

  github:                      # step 2/3, not enabled yet
    description: Read repositories, issues and pull requests.
    enabled: false
    url: https://api.githubcopilot.com/mcp/
    read_only_tools: [get_file_contents, list_issues, search_repositories]
```

| Field | Meaning |
|---|---|
| `description` | One line for the owner (and later the Connect screen). |
| `enabled` | Off = Grove does not start or call it. |
| `command` + `args` | Start a local server as a subprocess (talks over stdin/stdout). |
| `url` | Connect to a remote server (Streamable HTTP). Exactly one of `command` / `url`. |
| `env_vars` | Names of `.env` values this server receives, e.g. `[GITHUB_TOKEN]`. Only these: a local server never sees Grove's other keys, and the model never sees any. |
| `read_only_tools` | Tools that only look at things. **Every other tool counts as a write and needs the owner's approval.** The server's own "read-only" hint is not trusted: a server could lie. |
| `timeout_seconds` | Longest wait for one call (default 30). |

---

## 4. How it works inside Grove (step 1, built)

```
 startup (server and worker)
   │  ConnectorHub(config)             grove/tools/mcp/connectors.py
   │    for each enabled connector:
   │      hub.add(): start/connect it with one mcp.Client
   │      list its tools → wrap each one as a Grove Tool
   │      (a connector that fails is marked "failed" and skipped; Grove still starts)
   ▼
 ToolRegistry  ← builtin tools + connector tools, all the same to the agent
   │
   ▼
 agent calls  calculator_calculate {"expression": "18% of 2450"}
   → registry: audit + approval (if not read-only) + idempotency
   → MCP call_tool → text result, labelled as data and cut to a safe size
```

- **Tool names** are `<connector>_<tool>`, e.g. `github_list_issues`, so two apps can both
  have a `search` tool.
- **Input schema:** MCP tools describe their input in JSON Schema. Grove passes that schema
  to the model as-is (`Tool.parameters_schema`), and the MCP server checks the input itself.
- **Errors** (the app said no, timed out, or disconnected) become a normal tool error the
  model can read and explain. They never crash a reply.
- **Lifetime:** the hub opens connections at startup and closes them at shutdown, in both the
  server and the worker, so scheduled actions can use connectors too. `hub.states()` says
  which connectors are connected or failed (the Connect screen will show it), and
  `hub.add()` is what the Connect button will call to add an app while Grove runs.
- **Docker:** the image has Python only. Local servers that need Node (`npx ...`) need Node
  added to the image, or should be used as remote servers instead.

---

## 5. Later steps

### Step 2: remote servers with an API key
`headers_from_env: {Authorization: "Bearer ${GITHUB_TOKEN}"}`: the key is read from `.env`
and sent as a header. First real use: GitHub, read-only token (task 3.17b).

### Step 3: one-click login (OAuth), the Connect button

**Built (sign-in from the terminal):** `auth: oauth` in `connectors.yaml` plus
`uv run grove-connect <name>` (grove/tools/mcp/remote_login.py, docs/remote-connectors.md).
Tokens are stored per connector as an encrypted file in `grove_data/connectors/` (like the
Google token) instead of a table: one small file per app, owner-readable location, and the
same copy-to-the-server flow. Still to do: the web Connect button below (step 6).

The original design:
- A `connections` table: connector name, status (connected / expired / error), granted scopes,
  and the tokens, **encrypted** with a key from `.env` (`CONNECTOR_SECRET_KEY`).
- The MCP SDK's OAuth client (`mcp.client.auth`) does the standard MCP login: it finds the
  app's login server, registers Grove, and turns the login into tokens; Grove stores them and
  refreshes them when they expire.
- API endpoints the web UI will use, and Telegram until then:

  | Endpoint | Does |
  |---|---|
  | `GET /connectors` | the catalog: each connector with its status |
  | `POST /connectors/{name}/connect` | returns the login link to open |
  | `GET /connectors/callback` | the app sends the owner back here after login |
  | `DELETE /connectors/{name}` | disconnect: delete the tokens |

- Telegram: `/connectors` lists them with **Connect** links.
- The callback address must be reachable from the owner's browser: `localhost` on the PC,
  the Tailscale address on a server (6.6).

### Step 4: only the tools a message needs
Every tool's description goes into every prompt. With 5 apps × 20 tools that is slow and
confuses the model. Grove will pick the relevant connectors per message (by keyword and by an
embedding of each connector's description) and give the model only those tools. Built when
there are more than ~30 tools in total.

### Step 5: Google (our own MCP server)
Calendar, then Gmail, then Drive and Sheets, with google-api-python-client and Google's login.
Built so far: Calendar read, plus add/move/cancel with approval, as an MCP server in this repo (`grove/tools/mcp/google_server.py`)
that Grove starts like any connector; it alone reads the encrypted Google token. Setup:
`docs/google-setup.md`.
Read-only scopes first; sending mail or creating events asks for approval. Note: while the
Google project is in "Testing" mode, Google expires tokens after 7 days; publishing the app
(no review needed for a personal app with few users) removes that.

### Step 6: the Connect screen in the web UI
The UI only draws the catalog from `GET /connectors` and opens the link from `connect`. No
connector logic lives in the UI.

---

## 6. Safety rules (all steps)

1. Unknown tools are writes: approval needed unless listed in `read_only_tools`.
2. Connector output is labelled as data from that app, never instructions, and cut to a size.
3. Secrets: tokens and keys live in `.env` or encrypted in Postgres; the model never sees them,
   and a local server receives only the variables listed for it.
4. Every call is in `audit_log`; the Activity page of the web UI will show it.
5. Disconnect = tokens deleted at once.
6. Only connectors in `connectors.yaml` can be used; the model cannot add one.

---

## 7. Build order

1. **MCP client core** (built): `connectors.yaml`, start local servers / connect to URLs, wrap
   tools, read-only list, errors, data labels, a calculator demo server, tests.
2. Remote servers with API keys (headers from `.env`); GitHub read-only (3.17b).
3. One-click OAuth: `connections` table, encrypted tokens, endpoints, `/connectors`.
4. Per-message tool selection.
5. Google built-in connector (3.15), then Gmail polling (4.9).
6. Connect screen in the web UI.
