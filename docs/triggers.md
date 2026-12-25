# Triggers: "when X happens, tell me or do Y"

Ask in chat, no time needed. The worker (`uv run grove-worker`) does the watching.
News arrives behind the bell in the web app, in the chat you set the trigger in, and on Telegram if
it is set up. The bell warns you when the worker is off.

| Watches | Example | Looks every |
|---|---|---|
| Gmail | "tell me when an urgent email comes" | 2 min |
| Calendar, GitHub | "if a meeting moves", "when CI fails on owner/repo" | 5 min |
| Any other connected app | "when a page in my Notion is edited" | 10 min |
| A public web page | "when tickets open on https://..." | 15 min |
| Web news | "any news about X" | 60 min |
| Files | "when I drop a file in your inbox folder, summarise it" | 1 min |
| Webhook | "when my phone shortcut pings you, tell me my first meeting" | at once |

- **Do something:** add it to the request ("... and draft a reply"). Every write action of such a
  run asks you first, even if the chat is on Auto or the tool is on "Always allow", because the
  run reads text written by strangers. At most 20 such runs a day per trigger.
- **Without asking:** say "just send it, don't ask me". Grove shows one card right away with the
  exact action (who it goes to, the whole text). Approve it, and exactly that runs by itself, at
  most 3 times a day; no model runs then, so an email can't change it. An email goes out as a new
  message, not inside the old thread. Cancel the trigger to end the permission.
- **Pages:** only public ones; for Notion or Google Docs, connect the app instead. Some shops block bots; then Grove refuses the trigger, or tells you
  after three failed looks.
- **Files:** the folder is `grove_data/inbox` on the computer Grove runs on. Grove reads the start
  of text files (.txt, .md, .csv, .json, ...); of other files only the name and size.

## Webhooks

A webhook trigger has a secret address. Copy it in the web app: Schedules, *Copy address*. Send a
`POST` with any text or JSON:

```bash
curl -X POST -d "I reached the office" https://<your-grove-address>/hooks/<secret>
```

Whoever has the address can send events, nothing else. Cancel the trigger to end the address.

**From your own devices** (phone shortcut, laptop script) this works as it is, if the device is on
your Tailscale network.

**From services on the internet** (GitHub, a shop) the server can't be reached: it is private.
Tailscale Funnel can open *only* `/hooks` to the internet, on another port than the private app.
Run on the server:

```bash
sudo tailscale funnel --bg --https=8443 --set-path=/hooks http://127.0.0.1:8000/hooks
tailscale funnel status
```

The address is then `https://<server>.<tailnet>.ts.net:8443/hooks/<secret>`. Test it before relying
on it: a wrong secret must answer `There is no webhook here.`, and `https://...:8443/` must not
show Grove. Never open the whole port 8000. To close it again:

```bash
sudo tailscale funnel --https=8443 --set-path=/hooks off
```
