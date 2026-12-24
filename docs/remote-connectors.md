# Remote connectors with sign-in (OAuth)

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
