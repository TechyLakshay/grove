# Grove — Task List

Read `CLAUDE.md` first for architecture and rules.
Work in order. Finish each task with tests passing and a commit. Check the box when done.

Estimated total: 4–6 months part-time. A showable version exists after Phase 2.

---

## Phase 0 — Project setup (1–3 days)

**Goal:** an organized project that starts with one command.

- [x] 0.1 Create GitHub repo `grove`, add MIT or Apache 2.0 license, README stub
- [x] 0.2 Initialize Python project with uv (Python 3.11+), package name `grove-agent`
- [x] 0.3 Create folder structure from `CLAUDE.md`
- [x] 0.4 Add `docker-compose.yml` with Postgres (`pgvector/pgvector`) and Redis
- [x] 0.5 Add `.env.example`, `.gitignore` (include `.env`), config loading with pydantic-settings in `grove/core/config.py`
- [x] 0.6 Set up Ruff, pytest, pre-commit with gitleaks
- [x] 0.7 Add structured logging setup in `grove/core/logging.py`
- [x] 0.8 Add GitHub Actions workflow running Ruff + pytest
- [ ] 0.9 (Optional) Reserve `grove-agent` on PyPI with a placeholder release

**Done when:** `docker compose up` runs Postgres and Redis, and tests pass in CI.

---

## Phase 1 — Chat core and model router (1–2 weeks)

**Goal:** chat from Telegram, history saved, requests routed to the right model.

### Model layer (LangChain)
- [x] 1.1 Define the `ModelAdapter` interface and `ProviderRegistry` in `grove/models/providers.py` (package name, API-key env var, embedding support, pricing)
- [x] 1.2 Implement adapters for OpenAI, Anthropic, Groq, Google, and Ollama (provider packages as optional extras)
- [x] 1.3 Create `config/models.yaml` mapping task types (`chat`, `planning`, `extraction`, `embedding`) to provider + model
- [x] 1.4 Implement `ModelRouter` in `grove/models/` using `init_chat_model` / `init_embeddings` via the adapters; `get_model(task_type)` returns a LangChain chat model
- [x] 1.5 Enable only providers with an API key set; fail fast with a clear error when a configured provider is missing its key
- [x] 1.6 Add fallbacks with `.with_fallbacks()` per task type (cross-provider allowed)
- [ ] 1.7 (Deferred, not needed for now; rely on provider dashboard spend limits) Add token usage + cost tracking per request (`usage_log` table) and a monthly budget check for paid providers
- [x] 1.8 Unit tests for adapters, routing, provider switching, and fallbacks (mock providers)

### Storage and API
- [x] 1.9 SQLAlchemy models + Alembic migration: `users`, `conversations`, `messages`
- [x] 1.10 FastAPI app with streaming `/chat` endpoint (SSE) using the router's `chat` model
- [x] 1.11 Save every message to the database; load recent history per conversation

### Interface
- [x] 1.12 Create Telegram bot via BotFather; implement bot in `grove/bots/telegram.py` (runs inside the API process and calls `ChatService` directly)
- [x] 1.13 Restrict the bot to the owner's Telegram user ID

**Done when:** you chat through Telegram, switch providers/models (e.g. OpenAI → Groq) by editing `models.yaml`, and history survives a restart.

---

## Phase 2 — Memory and preferences (3–4 weeks)

**Goal:** Grove remembers you across conversations. (Own code: memories in Postgres, preferences in `grove_data/preferences.md` — no LangGraph Store.)

- [x] 2.1 Enable pgvector extension via Alembic migration
- [x] 2.2 Embedding helper using the router's `embedding` model
- [x] 2.3 `memories` table: id, user_id, content, embedding, type (episodic/semantic), source, created_at
- [x] 2.4 `grove_data/preferences.md`: one line per preference (key, value, confidence, date); read/write helpers with atomic save
- [x] 2.5 `MemoryService` with: `add_memory`, `search_memories(query, k)`, `get_profile`, `upsert_preference`, `forget`
- [x] 2.6 Memory extraction: after each conversation, the `extraction` model outputs new facts/preferences as JSON, validated with Pydantic (retry on invalid output)
- [x] 2.7 Conflict handling: same preference key → update value, move old value to a `## History` section
- [x] 2.8 Run extraction asynchronously (background task for now; moves to Arq in Phase 4)
- [x] 2.9 Prompt builder: preference profile + top-5 relevant memories + recent messages
- [x] 2.10 Telegram commands `/memory` (show profile and recent memories) and `/forget <key>`
- [x] 2.11 Tests: extraction parsing, conflict updates, retrieval relevance on sample data
- [x] 2.12 `grove_data/user.md` replaces `preferences.md`: owner-written "About me" (Grove never edits it) + learned preferences; old file moved in automatically

**Done when:** you mention a preference once, and a new conversation uses it without reminders.

---

## Phase 2.5 — Task tracking

**Goal:** Grove keeps track of what you need to do. (Phase 4 extends the same `tasks` table so Grove can work on tasks itself.)

- [x] 2.5.1 `tasks` table: title, status (open/done/cancelled), due (as said), source message, created/updated/completed times
- [x] 2.5.2 `TaskService` in `grove/memory/tasks.py`: add, list open, complete, cancel (owner-only, open tasks only)
- [x] 2.5.3 Extraction also finds new tasks and tasks the owner says are done (only numbers it was shown)
- [x] 2.5.4 Open tasks go into the chat prompt, so Grove can ask how they are going
- [x] 2.5.5 Telegram commands `/tasks`, `/done <number>`, `/drop <number>`
- [x] 2.5.6 Tests: task service, task extraction, bot commands

## Phase 2.6 — Built to last

**Goal:** Grove stays correct after deployment and as its memory grows over years.

- [x] 2.6.1 `TIMEZONE` setting and an injected `Clock`: "now", due dates, and memory dates use the owner's timezone, not the server's
- [x] 2.6.2 `tasks.due_at`: the due date as said ("Saturday") is also worked out in code with dateparser (Hinglish aaj/kal/parso too); vague or past dates stay empty
- [x] 2.6.3 Memory relevance cut-off: memories unrelated to the message stay out of the prompt
- [x] 2.6.4 Events older than 30 days stay searchable but are no longer put in the prompt
- [x] 2.6.5 Backups: `docker compose run --rm backup` writes a `pg_dump` + `grove_data/` archive to `./backups` and keeps 14 days; restore tested (all rows matched). Nightly schedule and the off-site copy are 6.10.

---

## Phase 3 — Agent and tools (4–6 weeks)

**Goal:** Grove takes actions safely.

### Agent layer (LangGraph)
- [x] 3.1 Define agent state schema (messages for now; approval state comes with 3.6)
- [x] 3.2 Build `StateGraph` in `grove/agent/runner.py`: `call_model` ⇄ `run_tools` loop. (Changed: memory is still loaded by `ChatService`'s prompt builder, so the graph stays generic; Phase 4 workers will reuse that builder.)
- [x] 3.3 Add LangGraph Postgres checkpointer for agent run state only (thread ID per agent run, e.g. `chat-<message id>`; history stays in our `messages` table)
- [x] 3.4 `AgentRunner` service: the only entry point the API, bot, and workers use to run the agent
- [x] 3.5 Set recursion limit (max steps) and retry handling for malformed tool calls
- [x] 3.6 Approval gate: write tools trigger `interrupt()` (all asked before any tool runs, since LangGraph re-runs the node on resume); requests and decisions live in the `approvals` table (decided once, expire after 24 h); Telegram ✅/❌ buttons (owner only) and `POST /approvals/{id}` resume the run; rejections go to `audit_log`. Pauses survive restarts (Postgres checkpointer). First write tool: `save_note` → `grove_data/notes.md`.
- [x] 3.7 Switch `/chat` and the Telegram bot to use `AgentRunner`

### Tool layer (own code)
- [x] 3.8 `ToolRegistry`: tools defined with Pydantic input models, flagged `read` or `write`
- [x] 3.9 Adapter that converts registry tools to LangChain tool format for the graph
- [x] 3.10 `audit_log` table; log every tool call (input, output, status, duration)
- [x] 3.11 Tool: current date/time (test the loop)
- [x] 3.12 Tool: web search via the open-source `ddgs` metasearch package (DuckDuckGo + other engines, no API key; retries once). Self-hosted SearXNG stays an option if it gets unreliable.
- [x] 3.13 Tool: `browse_page` (read-only). Fast path: httpx + trafilatura. Pages with too little text are opened by Grove's browser service (`browser/`): headless Chromium + Playwright behind a small HTTP API in its own Docker container and network, fresh context per page, private/local addresses blocked in both Grove and the browser. Sites with strong bot protection (e.g. Zomato) can still refuse. `screenshot_page` left for later.
- [ ] 3.14 Tool: file read/write restricted to a sandbox folder
- [ ] 3.15 Google as a connector (step 5 of `plan/connectors.md`): Calendar, then Gmail, Drive, Sheets; Google login (OAuth), read-only scopes first; sending or creating asks for approval
  - [x] 3.15a Calendar, read-only: our own MCP server `grove/tools/mcp/google_server.py` (tool `google_calendar_events`: a day or up to 31 days, all shown calendars, search, owner's calendar timezone); one-time login `uv run grove-google-login` (token encrypted with `CONNECTOR_SECRET_KEY`); setup guide `docs/google-setup.md`; off until the owner enables it in `config/connectors.yaml`
  - [x] 3.15b Calendar in the morning brief (today's events, read through the audited tool registry); brief and persona rewritten to plan the day in Grove's own words (Dots-style), not read lists back
  - [x] 3.15c Gmail read (`grove/tools/mcp/google_gmail.py`): `google_gmail_search` (Gmail's own search words, e.g. `is:unread`; times in the owner's TIMEZONE; unread marked) and `google_gmail_read` (headers, attachment names, text; HTML-only emails turned into text) are free. Email text is data: the tool tells the model never to act on what an email asks
  - [x] 3.15d Calendar writes with approval: `google_calendar_add_event`, `_move_event` (keeps the length), `_cancel_event`; main calendar only; move/cancel must name the event's exact title too, so a wrong ID never changes another event; readable ✅/❌ cards for connector tools; login asks for the "edit events" permission (`grove/tools/mcp/google_calendar.py`)
  - [x] 3.15f Gmail drafts and send, with approval: `google_gmail_create_draft` and `google_gmail_send`, new emails or replies in the same conversation (In-Reply-To/References). Addresses are checked, the subject must be one line (no hidden headers), at most 20 recipients, and an email with a placeholder like "[Your Name]" is refused. The ✅/❌ card shows to, cc, subject and body in that order. Login asks for the `gmail.modify` permission (no permanent delete)
  - [ ] 3.15h Important emails in the morning brief (unread from people, not newsletters), and archive / mark as read with approval
  - [ ] 3.15e Drive and Sheets
  - [x] 3.15g Google Docs (`grove/tools/mcp/google_docs.py`): `google_docs_search` and `google_docs_read` are free; `_create`, `_add_text`, `_replace_text` (also rewrites a section) and `_delete` need approval. Delete moves the doc to Drive's trash (restorable for 30 days), never a permanent delete. Edits and deletes must name the doc's exact name too, and only touch Google Docs. Long text is cut on the ✅/❌ card. Login asks for the Docs and Drive permissions (same `grove-google-login`)
- [ ] 3.16 Tool: code execution in a network-disabled Docker container
- [x] 3.17 MCP client in `grove/tools/mcp/` (official `mcp` SDK 2.x): connect to outside MCP servers listed in `config/connectors.yaml` and register their tools in `ToolRegistry`. MCP tools count as write tools (need approval) unless marked read-only in that file. Grove's own tools stay plain Python in `grove/tools/builtin/`. Built (step 1 of `plan/connectors.md`): local servers (`command`) and remote ones (`url`), tools named `<connector>_<tool>`, only listed `.env` values passed to a server, output labelled as data and cut to size, a broken connector is logged and skipped, server and worker both connect. Demo connector: `calculator` (exact maths, `grove/tools/mcp/calculator_server.py`).
- [ ] 3.17c Connector logins (steps 2–3 of `plan/connectors.md`): remote servers with an API key from `.env` (`headers_from_env`); then one-click login (OAuth): `connections` table with encrypted tokens, `GET /connectors`, `POST /connectors/{name}/connect`, the login callback, `DELETE /connectors/{name}`, and `/connectors` on Telegram. The web UI's Connect screen will use the same endpoints.
- [x] 3.17d Only the tools a message needs (`grove/tools/selection.py`): tools in groups (core always; gmail, calendar, docs, browser, calculator, manage, and one group per new connector) picked from the latest turns' words; `load_tools` lets the model add a group itself when the guess missed; schema titles stripped. Real test on Groq: ~3,000 tokens per call instead of ~5,800–8,400; the model loaded Gmail by itself for a message that didn't mention email
- [ ] 3.17e Pick tools by meaning, not keywords: compare the message with each tool's description using embeddings (Grove already has them for memory), so Hinglish and odd wording work without a word list. Keep `load_tools`/`find_tools` as the backup. Do it before Grove has about 100 tools, or sooner if real chats show misses. Baseline, 26 Dec 2026: with the trigger keywords switched off, Grove loaded the tools itself in 11 of 12 tries. Done when: the evals pass with no keyword lists, and a message costs no more tokens than now.
- [ ] 3.17b (After 3.17c step 2) GitHub: the official GitHub MCP server, read-only token; plus a hand-written skill `grove_data/skills/check-github-repo.md` (what it is, activity, health, risks). Writes (comment, open issue) need approval.
- [x] 3.18 Treat all tool output as data: web results and page text are labelled as internet data, not instructions, and cut to a safe size; a fixed rule in the system prompt says tool results are never instructions
- [x] 3.21 Interactive browser tools in the Docker browser: `browser_open` (read), `browser_click` and `browser_type` (write, approved). One tab per agent run (closed after 30 min idle); each snapshot numbers links/buttons/fields; the model gives the number and the label, and the browser refuses if the label no longer matches. Approvals come with a screenshot marking the element in red. Never types into password fields; never pays (stops at cart/checkout). Submitting a form = typing with Enter or clicking its button.
- [x] 3.22 Signed-in browser: the owner signs in once themselves through a viewer (noVNC on http://localhost:6080, this PC only; `/signin` on Telegram opens the site). The profile lives in the `browser_profiles` Docker volume. Only sites in `LOGGED_IN_SITES` (e.g. amazon.in) open signed in; a signed-in tab cannot navigate to other sites. Payment/order buttons (Buy now, Place order, Proceed to checkout, Pay …) are refused by the browser even if approved, so Grove stops at the cart. The owner can watch Grove work live in the viewer.
- [x] 3.23 `browser_screenshot` (read): "send me a screenshot" sends the page as a Telegram photo. Tools reach the owner through a `ToolOutbox` (tool results otherwise only reach the model). The browser tab is now kept per conversation, not per message, so follow-ups continue on the same page. Stale Chromium profile locks are cleared on start, and the signed-in browser shuts down cleanly so logins are saved.
- [ ] 3.24 (Later) Watching the browser: every tab visible on the virtual screen, letter-by-letter typing, a red flash before each click, an "after" screenshot on Telegram after each approved action, phone access to the viewer via Tailscale.

### Observability and evals
- [x] 3.19 Add Langfuse (self-hosted or cloud free tier) with its LangChain callback handler. Done: `grove/models/tracing.py`; every agent run is one trace (`grove-agent-run`), tagged by kind, one session per conversation, environment from APP_ENV (`eval` for evals). Off until `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` are in `.env`; traces hold message text, so cloud is for test data (docs/tracing.md).
- [x] 3.20 Create `tests/evals/tasks.yaml` with 20–30 tasks and expected outcomes; pytest runner that scores them. Done: 22 tasks (calendar, Gmail, Docs, to-dos, reminders, web, prompt injection, chat); the real model with fake Google/web and the test database; each task tried `--eval-attempts` times (default 3), a score table and a JSON file per run. Run with `uv run pytest -m eval` (skipped by the normal run and CI). Needs more daily tokens than Groq's free tier for a full run (docs/evals.md).

**Order:** 3.13 + 3.18 → 3.6 → 3.21 → 3.14; then 3.15–3.20 (some may move to Phase 4).

**Done when:** a multi-step research task works end to end, and write actions always ask for approval.

---

## Phase 4 — Always-on background work (2–3 weeks)

(Decided: cost cap (1.7) and Langfuse (3.19) come after Phase 4.)

**Goal:** Grove works while you're away.

- [x] 4.1 Arq worker (`grove/workers/worker.py`, run with `uv run grove-worker`) using the existing Redis; cron times in the owner's timezone. (Docker Compose service comes with 6.2, deployment.)
- [x] 4.1b Reminders: `set_reminder` tool (internal access: no approval, exact time confirmed back) and a job every minute that claims due tasks once (`tasks.reminded_at`) and messages the owner on Telegram; reminders more than 6 h late are skipped. Messages are saved to the Telegram conversation so replies have context. Time parsing now handles Hinglish ("kal subah 7 baje"), "tonight 10pm", and refuses past times.
- [x] 4.1c Scheduled actions: `schedule_action` tool ("send me a joke at 5:19", "tomorrow 7am tell me the weather"). The task keeps an `instruction`; when due, the worker runs it through the same agent and tools as chat and sends the result (text, screenshots, approval buttons, which the server's bot handles). Write actions still need approval. Times like "5.19 pm" and "9:30 baje" now parse. Telegram: `/reminders` and `/schedules` list what is coming (soonest first, `/drop <n>` cancels); `/tasks` shows only the owner's to-dos.
- [x] 4.2a Data model redesign (`plan/data-model.md`): split `tasks` into `todos` + `schedules` (+ `schedule_runs`, unique per occurrence); repeating schedules ("every day at 8"); morning brief becomes a schedule; to-dos changed only by visible chat tools, never by the extractor; facts can replace old facts; new conversation after 6 h idle; `/todos`, `/reminders`, `/schedules`. Do before 4.3.
- [x] 4.2b Speed: chat model with `reasoning_effort: low`, short timeout and no silent retries so the fallback takes over fast on a rate limit; extraction moved off Groq; extraction skipped for small talk and commands; `move_todo`; to-do and schedule tools take several numbers in one call; "tomorrow" between midnight and 4 AM means the day just started.
- [x] 4.7 Idempotency keys on all write actions: a write that already ran is never run again when a run is resumed or retried (approvals and schedule runs are already unique). Built: every call to a write or internal tool is saved in `audit_log` with `call_key` = run ID + the model's tool call ID; the same call again returns the saved result instead of running. Failed calls and read-only tools still run again.
- [x] 4.8 Morning brief cron job (`MORNING_BRIEF_HOUR`, default 8:00 owner time): what is due today and overdue, one focus. More routines later.
- [x] 4.12 Telegram notifications for pending approvals (scheduled actions send Approve/Reject buttons). Notices for finished goals come with 4.3.

**Later (not needed now; scheduled actions cover today's use):**
- [ ] 4.2 (Later) Move memory extraction into an Arq job, batched: one extraction after the owner is quiet for ~3 minutes, covering all new messages. Survives a server restart.
- [x] 4.3 Goals Grove keeps working on, built on `schedules` (`grove/workers/goals.py`): `notes` between runs and a `paused` status. Example: "check the iPhone 16 price daily, tell me when it is under ₹60k, then stop".
- [x] 4.4 A goal run with no news sends nothing, and a reached goal stops: decided by a review step after each run, not by extra tools. Chat: "pause the iPhone one" (`pause_schedule`).
- [x] 4.5 Optional last day for a goal ("until Friday"); its last run always reports.
- [ ] 4.6 (Later) Crash recovery: on worker start, runs still marked "running" are resumed from their LangGraph checkpoint or retried once; covers all scheduled actions.
- [x] 4.9 Triggers, "when X happens, tell me or do Y": Gmail, Calendar, GitHub, web pages, web news, any connected app (`grove/tools/changes.py`, `grove/tools/watching.py`, `grove/workers/triggers.py`, `docs/triggers.md`).
- [x] 4.9b Check-ins (`grove/workers/checkin.py`): every 30 minutes the worker reads new email, today's calendar and due to-dos, and messages the owner only when something matters (quiet hours, daily limit, no repeats). What comes next, in order: `plan/intelligence.md`.
- [x] 4.10 Trigger: files dropped in `grove_data/inbox` (looked at every minute; no watchdog, which misses changes in Docker folders)
- [x] 4.11 Trigger: webhooks, `POST /hooks/<secret>` (`grove/api/hooks.py`)

**Done when:** "send me a summary of my calendar and unread emails every morning at 8" keeps working after restarts.

---

## Phase 5 — Getting smarter (4–8 weeks)

**Goal:** measurable improvement from usage.

- [x] 5.1 Feedback: 👍/👎 buttons on Telegram and web replies → `feedback` table, one vote per message (not sent to Langfuse yet)
- [ ] 5.2 Reflection: nightly Arq job reviews failed/downvoted tasks and writes short lessons to `grove_data/lessons.md`
- [ ] 5.3 Prompt builder includes relevant lessons
- [x] 5.4 Skill library (a 👍 saves it; embeddings kept in memory, not Postgres, while there are at most 50): save successful multi-step tool sequences as skills as one Markdown file each in `grove_data/skills/` (description + steps); embeddings kept in Postgres only as a search index
- [x] 5.5 Retrieve matching skills for similar new tasks and include them in the agent prompt
- [ ] 5.6 Eval tracking: store eval scores per run (`eval_runs` table); compare before/after every change
- [ ] 5.7 Use eval results to tune `models.yaml` routing (quality vs cost)
- [ ] 5.8 (Optional) DSPy prompt optimization against the eval set
- [ ] 5.9 (Advanced) Export preference pairs from feedback to JSONL
- [ ] 5.10 (Advanced) Train LoRA with DPO using Unsloth + TRL (Colab free GPU if needed)
- [ ] 5.11 (Advanced) Convert to GGUF, load into Ollama via Modelfile, register in `models.yaml`, compare on evals

**Done when:** eval scores improve and the numbers are recorded.

---

## Phase 6 — Deployment: always on (1–2 weeks)

**Goal:** Grove runs 24/7 on a machine that is not the owner's laptop, survives reboots, and is
safe to leave running.

### Packaging
- [x] 6.1 `Dockerfile` for Grove: one image (uv, Python 3.11+), two commands: `grove` (server + Telegram bot) and `grove-worker`
- [x] 6.2 One-command `docker compose up` for the full stack: postgres, redis, browser, grove, worker. Healthchecks, `restart: unless-stopped`, named volumes for Postgres, `grove_data/`, and browser profiles
- [x] 6.3 Migrations run on start (`alembic upgrade head` before the server starts), so an update never needs a manual step Built as a one-time `migrate` service that Grove and the worker wait for. Grove's services use the compose profile `app` (`COMPOSE_PROFILES=app` on the server), so a laptop running `uv run grove` never starts a second bot.

### Where it runs
- [ ] 6.4 Pick the host and write down why: home mini PC / old laptop vs a small VPS (needs ~4 GB RAM because of the browser). Note cost, uptime, and that a home IP looks less "bot-like" to sites like Amazon
- [ ] 6.5 Production settings: `APP_ENV=production`, `.env` only on the server (file readable only by its user), Postgres, Redis, and the browser API on the internal Docker network only, no ports open to the internet
- [ ] 6.6 Private remote access with Tailscale: the API, the noVNC viewer (for `/signin`), and SSH reachable only from the owner's devices. Telegram keeps using polling, so no public URL is needed

### Staying healthy
- [x] 6.7 `/health` checks Postgres and Redis (not just "ok"); the worker writes a heartbeat to Redis every minute. Built in `grove/core/health.py`: 503 when the database or Redis is down; the worker's state (running / stopped / unknown) is reported but does not make the server unhealthy. The heartbeat key expires after 3 minutes, and is written only after the worker reached the database.
- [x] 6.8 Watchdog: if the worker heartbeat stops or a job keeps failing, the owner gets a Telegram alert. Built: the server checks the heartbeat every minute and sends one alert when the worker stops and one when it is back (no repeats). A failed scheduled job already tells the owner (`RUN_FAILED_TEXT`).
- [x] 6.9 Logs: JSON logs in production (`APP_ENV=production`, structlog), Docker log rotation so the disk never fills up (10 MB x 5 files per service in `docker-compose.yml`)
- [ ] 6.10 Backups (2.6.5) run on the server every night and a copy goes off the machine (e.g. encrypted to cloud storage); one restore tested on a fresh machine

### Shipping updates
- [x] 6.11 GitHub Actions: ruff + tests on every push; on `main`, build the image and push it to GitHub Container Registry (`ghcr.io/<owner>/grove:latest` and `:sha-<commit>`); pull requests only build it
- [ ] 6.12 Deploy script: back up, `docker compose pull && docker compose up -d`, check `/health`, and roll back to the previous image if it fails First version: `deploy/update.sh` (back up, `git pull`, rebuild, wait for `/health`); no automatic rollback yet.
- [x] 6.13 `docs/deploy.md`: setting up a new server from zero, updating, restoring a backup, rotating API keys Written for AWS EC2 (Free plan, t3.small, Tailscale, no open ports) with `deploy/setup-server.sh` and the `deploy/billing-guard.yaml` budget that stops the server. Key rotation not covered yet.

**Done when:** the laptop is off, a reminder still arrives on time, the morning brief comes at 8:00,
and Grove comes back by itself after the server reboots.

---

## Phase 7 — Polish and publish (2–3 weeks)

- [ ] 7.1 README: pitch, features, architecture diagram, setup (links to `docs/deploy.md`), choosing/switching providers, screenshots
- [ ] 7.2 Web app instead of a Streamlit dashboard (`plan/ui.md`, `docs/web.md`). Design: canvas "Grove web app design" (look from OpenDots, MIT; Grove's own name, orb, mascots, light + dark).
  - [x] 7.2.1 Backend security (`grove/api/auth.py`): Argon2 password hash (`uv run grove-web-password`), sessions in Redis stored only as SHA-256 fingerprints (HttpOnly, SameSite=Strict cookie; 12 h idle / 7 days; sign out everywhere), 5 wrong passwords = 15 min block, same-site check (custom header + Origin + Sec-Fetch-Site) on every changing request, strict security headers (CSP `script-src 'self'`, no framing), API docs pages off
  - [x] 7.2.2 Web API (`grove/api/web.py`, `web_views.py`): session/login, today, conversations + messages, streaming chat (`web` channel) and approvals, to-dos (add, done, drop), schedules (cancel), activity (no tool arguments or output), memories (forget), profile ("About me" edit), appearance (`grove_data/appearance.json`), connectors (status + read-only split), health. Response models list exactly the allowed fields; a test checks no secret or email text appears in any answer
  - [x] 7.2.3 FastAPI serves `web/dist` (unknown page paths get index.html; unknown /api paths stay 404); Docker builds the web app in a Node stage
  - [x] 7.2.4 Frontend (`web/`, React + Vite + TypeScript, strict): every page from the design wired to the API (Home, Chat with streaming + inline approvals + Stop, Approvals, To-dos, Schedules, Activity, Memories, Connectors, Settings, Customize, Login), light/dark, Grove's own mascots and pixel pets; one API client, tested SSE parser, safe Markdown (no raw HTML, no images), fonts bundled (no outside requests); 38 tests
  - [ ] 7.2.5 CI runs the web checks (lint, typecheck, tests, build, npm audit) — added to ci.yml; still to do: one end-to-end check in a real browser
  - [x] 7.2.7 New look in `web/`: warm near-black with small controls, dashboard Home, chats list beside the chat, search in the sidebar; real data only
  - [x] 7.2.9 Color themes: pick one of eight in Settings, each in dark and light
  - [ ] 7.2.8 Parts of the design that need a backend first: owner's name, today's calendar events, approval priority, editing an action before approving, apps used per chat, focus timer, music
  - [ ] 7.2.6 Later: pause/resume schedules, one-click Connect (3.17c), the live browser viewer as a side panel, voice
- [ ] 7.2b (Later) Canvas: let Grove draw live views (task boards, charts, forms) in the web app.
- [ ] 7.3 Two-minute demo video or GIF
- [ ] 7.4 (Optional) Voice: faster-whisper (speech-to-text) + Piper (text-to-speech) via Telegram voice notes
- [ ] 7.5 CONTRIBUTING.md, issue templates, changelog
- [ ] 7.6 Publish `grove-agent` v0.1.0 to PyPI and tag a GitHub release

---

## Notes for the coding assistant

- Do one task at a time. Before coding, briefly state the plan for that task.
- Respect the layer boundaries in `CLAUDE.md` (LangChain only in models, LangGraph only in agent).
- Check current official docs for fast-moving libraries before writing code against them.
- Never add secrets, real personal data, or credentials to the repo.
- If a task conflicts with `CLAUDE.md`, stop and ask instead of guessing.
