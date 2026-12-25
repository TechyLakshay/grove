# Remote connectors (OAuth sign-in or API token)

Many apps run their own MCP server on the internet (Notion, Linear, Atlassian, Stripe, ...).
Grove can use them like its built-in connectors. Most need you to sign in once; Grove then
keeps the login and renews it by itself.

Grove never sees your password: you sign in on the app's own page, and the app gives Grove a
token. The token is stored encrypted with `CONNECTOR_SECRET_KEY` from `.env`, the same key as
the Google login.

## Add one

1. Add it to `config/connectors.yaml` (Notion is there as an example):

   ```yaml
   notion:
     description: Your Notion pages and databases.
     enabled: false
     url: https://mcp.notion.com/mcp
     auth: oauth
     read_only_tools: []
   ```

2. Sign in, on a computer with a browser (your laptop):

   ```powershell
   uv run grove-connect notion
   ```

   The app's sign-in page opens. Approve, and the terminal says how many tools it has.
   If `CONNECTOR_SECRET_KEY` is missing, the command prints one to add to `.env` first.

3. Set `enabled: true` and restart Grove. The log shows `connector_connected connector=notion`.

4. **Safety:** every tool not in `read_only_tools` asks for your approval before it runs.
   Look at the tool names (Activity page or the log), and add only the ones that just read.

## Servers that take a token: GitHub

Some servers have no browser sign-in for apps like Grove; they take an API token instead.
GitHub's official server (`https://api.githubcopilot.com/mcp/`) is one. It is already in
`config/connectors.yaml` as `github`, and is skipped until its token is set.

1. On GitHub: **Settings → Developer settings → Personal access tokens → Fine-grained tokens →
   Generate new token**.
   - **Expiration:** 90 days (put a reminder in your calendar to renew it).
   - **Repository access:** only the repos you want Grove to see (or all, if you prefer).
   - **Permissions:** *Contents*, *Issues*, *Pull requests*, *Actions* (to see CI runs),
     *Metadata*: **Read-only** to start.
     Switch some to **Read and write** later if you want Grove to open issues or PRs.
2. Put it in `.env` (laptop and server), never in `connectors.yaml`:
   ```
   GITHUB_TOKEN=github_pat_...
   ```
3. Restart Grove. The log shows `connector_connected connector=github tools=...`.

Reading (repos, files, commits, issues, PRs) runs without asking. Anything that changes GitHub
(create or delete a repo, push files, open, edit or merge a PR, comment) shows an approval card,
and the token's own permissions are a second fence: a read-only token can't write at all.

Any other token server works the same way: `auth: token`, `token_env_var: NAME_OF_ENV_VALUE`,
and optional `headers` (never put a token in `headers`; Grove refuses an `Authorization` there).

## On the server

The server has no browser, so sign in on the laptop and copy the token file over:

```powershell
scp grove_data/connectors/notion_oauth.enc ec2-user@<server>:~/grove/grove_data/connectors/
```

The server's `.env` must have the **same** `CONNECTOR_SECRET_KEY` as the laptop. Then set
`enabled: true` there and run `docker compose up -d`.

## When something goes wrong

| You see | Means | Fix |
|---|---|---|
| `needs a sign-in: run uv run grove-connect notion` | No token yet, or it can no longer be renewed | Run the command again (and copy the file to the server) |
| `can't be read with this CONNECTOR_SECRET_KEY` | The key changed | Sign in again |
| The browser shows "Wrong address" | A stray request reached the sign-in page | Ignore it; finish signing in |
| Port 8765 in use | Something else uses the sign-in callback port | Close it and try again |

To disconnect: delete `grove_data/connectors/<name>_oauth.enc` and set `enabled: false`.

Not built yet: a **Connect** button in the web app (plan/connectors.md, step 6).
