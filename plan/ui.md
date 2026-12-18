# Grove web app

Status (15 Dec 2026): design approved (canvas "Grove web app design": OpenDots-style look, light and dark, Grove's own mascots); backend security and the web API built (tasks 7.2.1–7.2.3); frontend in progress (7.2.4).

Goal: a polished, product-quality web app for Grove: the owner chats, approves actions, and
sees their day, to-dos, schedules, memories, activity and connected apps in one place. It is
built for the owner first, but designed like a product that could be sold later (clean
design, onboarding, empty states, settings, strong security). Telegram stays; the web app is
a second face for the same Grove, using the same services and the same safety rules.

## 1. Where the look comes from: OpenDots

<https://github.com/CopilotKit/OpenDots>: an open-source take on OpenAI Dots by the
CopilotKit team. **MIT licence**, so we may copy and change its code as long as we keep its
copyright notice (`web/LICENSE.opendots`, plus a line in the README). It is no longer
maintained (merged into OpenBot), so we copy once and own our copy; we never depend on it.

What we take:

- **The look:** `src/client/style.css` (colours, spacing, typography), the layout (left
  sidebar, breadcrumb top bar, centred chat column, side panel), light/dark theme.
- **The components' markup:** app shell, conversation list, chat transcript and composer,
  the "Approve & run" card, the connections list, Scheduled & activity and Memories panels,
  the settings dialog.

What we do **not** take:

- **CopilotKit and AG-UI:** OpenDots' chat talks to its own Node server through CopilotKit.
  Grove's brain is Python (FastAPI + LangGraph), so we keep the markup and talk to Grove's
  own API instead.
- **Its server**, **Spaces / pages editor** (Grove uses Google Docs), **voice calls**,
  **Slack**, **telemetry**, **"Dot computers"** (Grove's browser viewer can come later).
- **The name, logo and mascot.** It is Grove's own brand (name, logo, a Grove mascot and
  colour). OpenDots' look is the starting point, not the identity.

## 2. Pages and features

| Page | What the owner gets |
|---|---|
| **Today** (home) | Greeting, today's calendar, to-dos due and overdue, actions waiting for approval, next reminders, what Grove did since yesterday. The Dots "your day at a glance" page. |
| **Chat** | Conversation list; streaming replies with Markdown; tool steps shown as small cards ("Searched Gmail", "Read Journal doc"); ✅/❌ approval cards inline; stop button; new chat. |
| **Approvals** | Every action waiting for the owner in one inbox, with the full details (the whole email, the doc change, the event). Approve or reject; history of past decisions. |
| **To-dos** | Open, due, overdue, done; mark done, drop; filter. |
| **Schedules** | Reminders, scheduled actions, morning brief: next run, last result, pause, resume, delete; history of runs. |
| **Activity** | The audit log made readable: every tool call, by Grove or the owner, with time, status, app and details; filter by app and status. Muse-style trust: "what did Grove do?" |
| **Memories** | What Grove remembers (search, delete) and the "About me" profile (`user.md`, editable). |
| **Connectors** | An app gallery like a SaaS integrations page: a card per app (Google Calendar, Docs, Gmail, calculator; more later) with logo, status (connected / needs login / failed), what it can read, what needs approval, and a Connect / Reconnect / Disconnect button. One-click Connect is task 3.17c; until then the card shows the exact step to run. |
| **Settings** | Profile; models in use (read-only view of `models.yaml`); notifications; security (change password, sign out everywhere, active sessions); data (backup status); system health (Postgres, Redis, worker, connectors). |

Product polish, on every page:

- Loading skeletons, empty states that say what to do next, friendly error messages (never a
  stack trace), toasts for completed actions, undo where it is safe.
- Command palette (Ctrl+K): jump to a page, start a chat, search to-dos and memories.
- Keyboard shortcuts; works on phone screens (responsive); light and dark mode; accessible
  (keyboard navigation, focus rings, contrast, screen-reader labels).
- First-run onboarding: set the password, check health, connect Google, say hello.

Kept for later (not now): multiple users and accounts, billing, a public sign-up page. The API
already scopes data by `user_id`, so adding accounts later doesn't mean starting over.

## 3. Safety (non-negotiable)

**Secrets never leave the server.** API keys, Google tokens, `CONNECTOR_SECRET_KEY`, the
database URL and the Telegram token are never sent to the browser, in any form.

- Every API response is a Pydantic **response model that lists exactly the fields allowed**
  out. No route returns a raw database row, a settings object or connector config.
- Connector status shows "connected / needs login", never a token, key or env value.
- A test calls every route and fails if any secret value from the test environment appears
  in any response. The frontend bundle is checked the same way after each build (plus
  gitleaks); no secret ever goes into a `VITE_` variable.

**Login and sessions.**

- One owner password, stored only as an **Argon2 hash** (`WEB_PASSWORD_HASH` in `.env`;
  a command creates it). The plain password is never stored or logged.
- Session in an **HTTP-only, SameSite=Strict cookie** (Secure on HTTPS), with a server-side
  session in Redis that expires (e.g. 7 days, or 12 hours idle). Sign out ends it on the
  server; "sign out everywhere" ends all of them.
- Login attempts are **rate-limited** and slowed after failures; every login is audit-logged.
- Nothing sensitive in `localStorage`: the browser holds only the cookie, which scripts
  cannot read.

**Requests.**

- Same origin only: no CORS. Every changing request (POST, PUT, DELETE) also needs a custom
  header and a matching `Origin`, which blocks cross-site request forgery.
- Security headers on every response: a strict Content-Security-Policy (only our own
  scripts, no inline scripts), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`.
- Inputs are validated with Pydantic, like the rest of Grove.

**Showing outside content.** Emails, docs, web pages and tool output are data from outside:

- Rendered as text or as Markdown **without raw HTML**; links open in a new tab with
  `rel="noopener noreferrer"`; images from emails are not loaded.
- The same "data, not instructions" rule as chat: nothing shown in the UI can make Grove act.

**Actions.**

- Grove's own write actions still stop at an approval card, exactly as on Telegram; the
  card shows the full details (the whole email before it is sent).
- Clicks by the owner (mark done, pause a schedule, delete a memory) need no approval but
  are audit-logged. Deleting asks "are you sure?" first.

**Where it runs.** Listens on localhost only; on a server it is reached through Tailscale
(task 6.6), never opened to the public internet. Dependencies are pinned in a lockfile and
checked in CI (`npm audit`, plus the existing Python checks).

## 4. Backend work (Python, in `grove/api/`)

New routes under `/api`, each a thin layer over a service that already exists:

| Route | What |
|---|---|
| `POST /api/login`, `POST /api/logout`, `POST /api/logout-all`, `GET /api/session` | Login and sessions |
| `GET /api/today` | Everything the Today page shows, in one call |
| `GET /api/conversations`, `GET /api/conversations/{id}/messages` | Conversation list and history |
| `POST /api/chat`, `POST /api/approvals/{id}` | The existing streaming chat and approvals, behind the session check |
| `GET /api/approvals` | Actions waiting, and past decisions |
| `GET /api/todos`, `POST /api/todos/{id}/done`, `POST /api/todos/{id}/drop` | To-dos |
| `GET /api/schedules`, `POST /api/schedules/{id}/pause`, `/resume`, `DELETE /api/schedules/{id}` | Schedules |
| `GET /api/activity` | Audit log, newest first, paged, filtered |
| `GET /api/memories`, `DELETE /api/memories/{id}`, `GET/PUT /api/profile` | Memories and `user.md` |
| `GET /api/connectors` | Each connector: name, description, status, tools, read-only or not |
| `GET /api/health` | System health for Settings |

Tests for every route (pytest + httpx), including the "no secrets in any response" test and
"every route refuses a request without a session".

## 5. Frontend (`web/`)

- **React + Vite + TypeScript**, the same as OpenDots, so its components copy over with few
  changes. Icons from `lucide-react`, Markdown with `react-markdown` (raw HTML off).
- `web/src/api.ts`: one small typed client for Grove's API (fetch + reading the SSE stream),
  the only place that talks to the server.
- **Development:** `npm run dev` in `web/` (port 5173) forwards `/api` to Grove on port 8000.
- **Use:** `npm run build` writes plain files to `web/dist/`; FastAPI serves them, so
  `http://localhost:8000` is the whole app. The Docker image builds them too.
- ESLint, Prettier, TypeScript strict mode; Vitest tests for `api.ts`, the approval card and
  safe rendering of outside content. CI runs them.

## 6. Build order

1. **Look first:** copy the OpenDots shell and styles into `web/` (keeping the licence) with
   Grove's brand, every page with fake data, so the design can be checked before wiring.
2. **Safe login:** password hash, sessions, security headers, CSRF check, the "no secrets"
   test.
3. **Chat:** conversations, streaming, tool-step cards, approval cards. First usable version.
4. **Today and Approvals.**
5. **To-dos, Schedules, Activity.**
6. **Memories and Connectors.**
7. **Settings and onboarding.**
8. FastAPI serves `web/dist`; Docker builds it; CI runs the web checks; `docs/web.md`.

Each step ends with tests and a working state, then a commit.
