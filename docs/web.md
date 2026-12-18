# Grove's web app

Grove's web app is a second way to use Grove, next to Telegram. It has a chat with approval
cards, and pages for Home, Approvals, To-dos, Schedules, Activity, Memories, Connectors,
Settings, and a screen to customise your assistant. It talks to the same Grove, with the same
memory, tools and safety rules.

## First time

1. Set a password. Only a scrambled (hashed) form of it is saved:

   ```powershell
   uv run grove-web-password
   ```

   Paste the `WEB_PASSWORD_HASH='...'` line it prints into `.env`, keeping the single quotes.
   If you forget the password, run the command again.

2. Build the web app once. You need Node.js 24:

   ```powershell
   cd web
   npm install
   npm run build
   cd ..
   ```

3. Start Grove as usual (`docker compose up -d`, then `uv run grove`) and open
   **http://localhost:8000**. Sign in with your password.

In Docker (`COMPOSE_PROFILES=app`), the image builds the web app itself, so you can skip step 2.

## On your phone (Tailscale)

1. Install Tailscale on the PC and the phone, and sign in with the same account on both.
2. On the PC: `tailscale serve --bg 8000`. Your address is `https://<pc-name>.<tailnet>.ts.net`
   (see `tailscale status`).
3. In `.env`: `WEB_ALLOWED_ORIGINS=https://<pc-name>.<tailnet>.ts.net` and
   `WEB_SECURE_COOKIES=true`, then restart Grove.
4. Open that address on the phone. Only devices signed in to your Tailscale can reach it.

## Working on the web app

Run Grove (`uv run grove`) and, in a second terminal:

```powershell
cd web
npm run dev
```

Open **http://localhost:5173**. Changes show up as you save, and `/api` calls go to Grove on
port 8000. Before you commit, run `npm run lint`, `npm run typecheck`, `npm test` and
`npm run build`.

## How it stays safe

- **Your password** is stored only as an Argon2 hash in `.env`.
- **Sign-in** gives your browser a random key in an HttpOnly, SameSite=Strict cookie. Page
  scripts can't read it, and other websites can't send it. Redis keeps only a fingerprint of
  the key.
- **Sessions end** after 12 idle hours or 7 days (`WEB_SESSION_IDLE_HOURS`,
  `WEB_SESSION_DAYS`). **Settings › Security › Sign out everywhere** ends every session at once.
- **Wrong passwords:** after 5, sign-in is blocked for 15 minutes.
- **Other websites can't act for you.** Every request that changes something needs a header
  that only Grove's own page sends, and must come from the same site.
- **Strict browser rules.** Only Grove's own scripts may run, the page can't be shown inside
  another site, and nothing loads from other servers (fonts are bundled).
- **No secrets reach the browser.** API keys, Google tokens, connector settings and the
  database address are never sent. The Activity page shows what Grove did, but not the email,
  doc or web page text involved. A test checks every page's data for secrets.
- **Outside text is shown as text.** Emails, docs and web pages are never run as code, and
  images inside them are not loaded.
- **Approvals work as on Telegram.** Nothing is sent, booked, edited or deleted until you
  press Approve.
- **Only you can reach it.** Grove listens on this computer only. On a server, reach it
  through Tailscale (task 6.6) and set `WEB_SECURE_COOKIES=true`. Never open it to the public
  internet.
