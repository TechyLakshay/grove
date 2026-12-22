# Connecting Slack

Grove reads, searches and sends Slack messages **as you**, with a token from a small Slack app
that you create in your own workspace (10 minutes, free).

What Grove can do:

| Free (no approval) | Asks you ✅/❌ first |
|---|---|
| List your channels and DMs | Send a message (to a channel, a person, or a thread) |
| Read a channel, DM or thread | Edit one of your messages |
| Search messages | Delete one of your messages |
| | Add an emoji reaction |

Grove only sees what you can see, and never acts because a message asks it to.

## 1. Create the Slack app

1. Open **api.slack.com/apps** (signed in to your workspace) → **Create New App** →
   **From scratch**.
2. Name: `Grove`. Workspace: yours. → **Create App**.

## 2. Give it permissions

**OAuth & Permissions** (left menu) → **Scopes** → **User Token Scopes** (not Bot Token
Scopes) → **Add an OAuth Scope**, and add each of these:

| Scope | Lets Grove |
|---|---|
| `channels:read`, `groups:read`, `im:read`, `mpim:read` | see your channels and DMs |
| `channels:history`, `groups:history`, `im:history`, `mpim:history` | read their messages |
| `users:read` | show people's names |
| `search:read` | search messages |
| `chat:write` | send, edit and delete your messages |
| `im:write` | start a DM with someone you never wrote to |
| `reactions:write` | add emoji reactions |

## 3. Install it and copy the token

1. Same page, top: **Install to Workspace** → **Allow**. (If your workspace needs an admin's
   approval, click **Request** and wait for it.)
2. Copy the **User OAuth Token**. It starts with `xoxp-`.
3. Put it in `.env`:

   ```
   SLACK_USER_TOKEN=xoxp-...
   ```

4. In `config/connectors.yaml`, set `enabled: true` under `slack`.
5. Restart Grove and the worker (`uv run grove`, `uv run grove-worker`, or
   `docker compose up -d` on a server).

Try it: *"What's new in #general?"*, *"Any Slack messages from Rahul today?"*,
*"Reply in that thread: I'll send it by 5."*

## Keep the token safe

The token **is you** in Slack: anyone who has it can read your messages and post as you.
- It lives only in `.env` (never in git or a chat). Only Grove's Slack server process gets it.
- To cut Grove off at once: api.slack.com/apps → Grove → **OAuth & Permissions** →
  **Revoke All OAuth Tokens** (or remove the app from the workspace).

## Something went wrong?

| Grove says | Fix |
|---|---|
| "Slack is not connected yet" | `SLACK_USER_TOKEN` is missing in `.env`; add it and restart |
| "Slack refused the token" | The token was revoked or the app removed: reinstall (step 3) and copy the new token |
| "missing the permission …" | Add that scope (step 2), click **Reinstall to Workspace**, copy the new token |
| "More than one person matches" | Tell Grove the full name, e.g. "Rahul Sharma" |
| "Slack asks Grove to slow down" | Wait the seconds it says; Slack limits how fast apps can read |
| Grove never uses Slack | Check `enabled: true` and the startup log for `connector_failed` |
