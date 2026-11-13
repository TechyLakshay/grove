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
- [ ] 2.6.5 Backups: nightly `pg_dump` + `grove_data/` archive, restore tested, export command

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
- [ ] 3.15 Tool: Google Calendar + Gmail (OAuth, read-only scopes first)
- [ ] 3.16 Tool: code execution in a network-disabled Docker container
- [ ] 3.17 MCP client in `grove/tools/mcp/` (official `mcp` SDK): connect to outside MCP servers listed in `config/mcp_servers.yaml` and register their tools in `ToolRegistry`. MCP tools count as write tools (need approval) unless marked read-only in that file. Grove's own tools stay plain Python in `grove/tools/builtin/`.
- [x] 3.18 Treat all tool output as data: web results and page text are labelled as internet data, not instructions, and cut to a safe size; a fixed rule in the system prompt says tool results are never instructions
- [x] 3.21 Interactive browser tools in the Docker browser: `browser_open` (read), `browser_click` and `browser_type` (write, approved). One tab per agent run (closed after 30 min idle); each snapshot numbers links/buttons/fields; the model gives the number and the label, and the browser refuses if the label no longer matches. Approvals come with a screenshot marking the element in red. Never types into password fields; never pays (stops at cart/checkout). Submitting a form = typing with Enter or clicking its button.
- [x] 3.22 Signed-in browser: the owner signs in once themselves through a viewer (noVNC on http://localhost:6080, this PC only; `/signin` on Telegram opens the site). The profile lives in the `browser_profiles` Docker volume. Only sites in `LOGGED_IN_SITES` (e.g. amazon.in) open signed in; a signed-in tab cannot navigate to other sites. Payment/order buttons (Buy now, Place order, Proceed to checkout, Pay …) are refused by the browser even if approved, so Grove stops at the cart. The owner can watch Grove work live in the viewer.
- [x] 3.23 `browser_screenshot` (read): "send me a screenshot" sends the page as a Telegram photo. Tools reach the owner through a `ToolOutbox` (tool results otherwise only reach the model). The browser tab is now kept per conversation, not per message, so follow-ups continue on the same page. Stale Chromium profile locks are cleared on start, and the signed-in browser shuts down cleanly so logins are saved.
- [ ] 3.24 (Later) Watching the browser: every tab visible on the virtual screen, letter-by-letter typing, a red flash before each click, an "after" screenshot on Telegram after each approved action, phone access to the viewer via Tailscale.

### Observability and evals
- [ ] 3.19 Add Langfuse (self-hosted or cloud free tier) with its LangChain callback handler
- [ ] 3.20 Create `tests/evals/tasks.yaml` with 20–30 tasks and expected outcomes; pytest runner that scores them

**Order:** 3.13 + 3.18 → 3.6 → 3.21 → 3.14; then 3.15–3.20 (some may move to Phase 4).

**Done when:** a multi-step research task works end to end, and write actions always ask for approval.

---

## Phase 4 — Always-on background work (2–3 weeks)

**Goal:** Grove works while you're away.

- [ ] 4.1 Set up Arq worker (`grove/workers/`) using existing Redis; add worker to Docker Compose
- [ ] 4.2 Move memory extraction from Phase 2 into an Arq job
- [ ] 4.3 Extend the `tasks` table for background work: statuses (running/failed/paused), plan, schedule, LangGraph thread_id, last_run, result
- [ ] 4.4 Extend `TaskService`: pause and resume tasks Grove works on; Telegram commands for each
- [ ] 4.5 Worker job that runs a task through `AgentRunner`
- [ ] 4.6 Crash recovery: on worker start, resume interrupted tasks from their LangGraph checkpoint
- [ ] 4.7 Idempotency keys on all write actions
- [ ] 4.8 Arq cron jobs for recurring routines (e.g. morning briefing)
- [ ] 4.9 Trigger: Gmail polling every N minutes
- [ ] 4.10 Trigger: watchdog folder watcher
- [ ] 4.11 Trigger: `/webhook` endpoint (with a secret token)
- [ ] 4.12 Telegram notifications for finished tasks and pending approvals

**Done when:** "send me a summary of my calendar and unread emails every morning at 8" keeps working after restarts.

---

## Phase 5 — Getting smarter (4–8 weeks)

**Goal:** measurable improvement from usage.

- [ ] 5.1 Feedback: 👍/👎 buttons on Telegram replies → `feedback` table (also sent to Langfuse as scores)
- [ ] 5.2 Reflection: nightly Arq job reviews failed/downvoted tasks and writes short lessons to `grove_data/lessons.md`
- [ ] 5.3 Prompt builder includes relevant lessons
- [ ] 5.4 Skill library: save successful multi-step tool sequences as skills as one Markdown file each in `grove_data/skills/` (description + steps); embeddings kept in Postgres only as a search index
- [ ] 5.5 Retrieve matching skills for similar new tasks and include them in the agent prompt
- [ ] 5.6 Eval tracking: store eval scores per run (`eval_runs` table); compare before/after every change
- [ ] 5.7 Use eval results to tune `models.yaml` routing (quality vs cost)
- [ ] 5.8 (Optional) DSPy prompt optimization against the eval set
- [ ] 5.9 (Advanced) Export preference pairs from feedback to JSONL
- [ ] 5.10 (Advanced) Train LoRA with DPO using Unsloth + TRL (Colab free GPU if needed)
- [ ] 5.11 (Advanced) Convert to GGUF, load into Ollama via Modelfile, register in `models.yaml`, compare on evals

**Done when:** eval scores improve and the numbers are recorded.

---

## Phase 6 — Polish and publish (2–3 weeks)

- [ ] 6.1 README: pitch, features, architecture diagram, setup, choosing/switching providers, screenshots
- [ ] 6.2 One-command `docker compose up` for the full stack
- [ ] 6.3 Streamlit dashboard: tasks, memories, preferences, costs, audit log, eval scores
- [ ] 6.3b (Later) Canvas: let Grove draw live views (task boards, charts, forms) in its own web interface. Parked until Grove has a UI beyond Telegram.
- [ ] 6.4 Two-minute demo video or GIF
- [ ] 6.5 (Optional) Voice: faster-whisper (speech-to-text) + Piper (text-to-speech) via Telegram voice notes
- [ ] 6.6 CONTRIBUTING.md, issue templates, changelog
- [ ] 6.7 Publish `grove-agent` v0.1.0 to PyPI and tag a GitHub release

---

## Notes for the coding assistant

- Do one task at a time. Before coding, briefly state the plan for that task.
- Respect the layer boundaries in `CLAUDE.md` (LangChain only in models, LangGraph only in agent).
- Check current official docs for fast-moving libraries before writing code against them.
- Never add secrets, real personal data, or credentials to the repo.
- If a task conflicts with `CLAUDE.md`, stop and ask instead of guessing.
