# Tracing with Langfuse

Langfuse shows each agent run step by step: the prompt, every model call (with tokens and
time), every tool call and its result, and the reply. Use it to see *why* Grove did
something, or where a slow reply spent its time.

Each run is one trace named `grove-agent-run`:
- It's **tagged** with its kind: `chat`, `eval`, …
- It's **grouped into a session** per conversation, so a whole chat can be read in order.
- Its **environment** is `development` or `production` (from `APP_ENV`), or `eval` for eval runs.

## Privacy first

Traces contain your messages, emails Grove read, calendar events and tool results, and they
are sent to the Langfuse server. So:

- **Langfuse Cloud** is a third-party service. It's fine for **evals**, where all data is
  fake. Think twice before turning it on for the **live Grove** with your real data.
- **Self-hosted Langfuse** keeps traces on your own machine. It needs several services
  (Postgres, ClickHouse, Redis, object storage), so it's too heavy for a small server, but
  fine on a laptop.

Tracing is **off** until both keys are set. Nothing is sent without them.

## Turn it on

1. Create a free account at https://cloud.langfuse.com (EU) or https://us.cloud.langfuse.com
   (US). The free Hobby plan includes 50k units a month: a unit is one trace, one model
   call or one tool call.
2. Create a project, then **Settings → API keys → Create**.
3. Put the keys in `.env` (never in git):

   ```
   LANGFUSE_PUBLIC_KEY=pk-lf-...
   LANGFUSE_SECRET_KEY=sk-lf-...
   LANGFUSE_BASE_URL=https://cloud.langfuse.com
   ```

4. Restart Grove (`uv run grove`, `uv run grove-worker`), or just run the evals. You'll see
   `tracing_enabled` in the log, and traces appear in Langfuse within a few seconds.

To turn it off again, empty `LANGFUSE_PUBLIC_KEY` and restart.

## How it works

- `grove/models/tracing.py` creates a `Tracer`. With keys, it wraps Langfuse's LangChain
  callback handler; without them, it does nothing.
- `AgentRunner` adds the tracer's settings to each run: the callback, the trace name, the tag
  and the session. LangGraph passes them on to every model call inside the run.
- On shutdown, Grove sends any traces still waiting (`tracer.flush()`).
