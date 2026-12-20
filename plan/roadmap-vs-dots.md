# Grove vs OpenAI Dots: where we are and what's left

Written 15 Dec 2026, after Google Calendar, Docs and Gmail were added. Decision: the UI comes
next (`plan/ui.md`); the gaps below are parked and picked up after it. Model speed and
optimization are also parked on purpose: ship the UI first, tune later.

## What Grove has today

- **Foundation:** uv, Ruff, pytest, pre-commit (with gitleaks), CI, structured logs, Docker
  Compose (Postgres + pgvector, Redis, browser), Docker images, migrations on start.
- **Models:** any provider (OpenAI, Anthropic, Groq, Google, Ollama) through `models.yaml`;
  fallbacks across providers.
- **Chat:** streaming `/chat` (SSE), Telegram bot for the owner only, history saved.
- **Memory:** pgvector memories, `user.md`, strict extraction rules, `/memory`, `/forget`,
  to-dos found in chat, owner timezone, backups.
- **Agent:** LangGraph loop, step limit, ✅/❌ approval before every change, audit log,
  idempotency (no double runs).
- **Tools:** web search, page reading, signed-in browser with screenshots, to-dos, reminders,
  scheduled actions, calculator.
- **Connectors (MCP):** central `ConnectorHub`; Google Calendar (read, add, move, cancel),
  Google Docs (read, create, edit, delete to trash), Gmail (search, read, draft, send).
- **Background:** Arq worker, reminders, scheduled jobs, morning brief with the calendar,
  approval alerts on Telegram.
- **Reliability:** health checks, worker watchdog alerts, JSON logs, log rotation.
- **Persona:** Dots-style replies that plan the day instead of reading lists back.

## Compared with Dots

| Feature | Dots | Grove |
|---|---|---|
| Always on, in the background | ✅ | ✅ worker, schedules, morning brief |
| Remembers the user, learns preferences | ✅ | ✅ memory + `user.md` |
| Personal tone | ✅ | ✅ |
| Connected apps | ✅ many | 🟡 Google (Calendar, Docs, Gmail) + browser |
| Takes actions in apps | ❌ read-only at launch | ✅ with approval (ahead of Dots) |
| Approvals + audit log | 🟡 | ✅ |
| Goals it keeps working on | ✅ core feature | ❌ tasks 4.3–4.6 |
| Reacts to events (new email, a bug) | ✅ | ❌ task 4.9 (Gmail polling) |
| Gets smarter from feedback | ✅ | ❌ Phase 5 (👍/👎, lessons, skills) |
| App / web UI | ✅ | ❌ next: `plan/ui.md` |
| One-click Connect | ✅ | ❌ task 3.17c |
| Private, self-hosted, free | ❌ | ✅ |
| Any AI model | ❌ | ✅ |
| Runs 24/7 | ✅ | 🟡 Docker ready, no server yet (Phase 6) |

## Order after the UI

1. **Goals Grove keeps working on** (4.3–4.6): the core of Dots.
2. **Reacting to events** (4.9): "an important email just came in."
3. **One-click Connect** (3.17c), which the UI's Connectors page needs.
4. **Only the tools a message needs** (3.17d): about 30 tools are sent with every message now.
5. **Langfuse** (3.19) and an **eval set** (3.20), then **learning** (Phase 5).
6. **A server** (Phase 6) when one is available.

Parked ideas, not in `TASKS.md` yet: a calling agent (phone calls with approval, through a
voice-call service), a life-areas profile, an evening wrap-up, a weekly review, habits,
smart nudges, a reviewer step before outgoing emails, an activity view.
