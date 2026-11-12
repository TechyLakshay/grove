# How each feature works

The technical plan for Grove's "game-changing" features: how each one is built from Grove's
architecture. Grove's role in one word: **Steward**, someone who looks after your life with
your permission.

## The six building blocks

Every feature below is built from the same six blocks. Three of them already exist.

```
             ┌──────────────── WHEN does Grove act? ─────────────────┐
             │ 1. Clock: Arq cron jobs (8am, every 5 min, Sunday)    │
             │ 2. Triggers: new email, webhook, file added           │
             │    + you sending a message (already built)            │
             └───────────────────────┬───────────────────────────────┘
                                     ▼
┌─ WHAT does it know? ─┐   ┌──── HOW does it think? ────┐   ┌─ WHAT can it do? ─┐
│ 3. Memory (built)    │──▶│ 4. Agent loop (LangGraph)  │──▶│ 5. Tools          │
│  memories, user.md,  │   │  model → tool → model → …  │   │  read: search,    │
│  tasks + new tables: │◀──│  checkpointer (resumable)  │   │   calendar, mail  │
│  goals, people       │   │  interrupt() for approval  │   │  write: send,     │
└──────────────────────┘   └─────────────┬──────────────┘   │   create event    │
                                         ▼                  └───────────────────┘
                           ┌──── HOW does it reach you? ────┐
                           │ 6. Telegram (built): text,     │
                           │  + voice, photos, buttons      │
                           └────────────────────────────────┘
```

**Key point:** about 80% of these features need no agent at all. They are just
**a scheduled job → a database query → one model call → a Telegram message**. Only research,
email, and calendar need the full agent loop.

## 1. Grove speaks first

| Feature | How it works technically |
|---|---|
| **Morning brief** | An Arq cron job runs at 8:00 IST. It queries tasks due today, reads the calendar (a tool), and adds the top memories. The chat model writes 4 lines, and `bot.send_message(owner_id, ...)` sends them. About 60 lines of code. |
| **Evening check-in** | Same idea at 21:00. Your reply goes through the normal chat flow, and the existing extraction marks tasks done (`completed_task_ids`). |
| **Deadline reminders** | Add `due_at` (a real datetime) and `reminded_at` to `tasks`. A job runs every 5 minutes: `WHERE due_at < now() + 1 hour AND reminded_at IS NULL`, sends a reminder, then sets `reminded_at`. Setting `reminded_at` means the same reminder is never sent twice. |
| **Promise follow-ups** | Extraction already finds "I'll call the client Monday" as a task. Add `follow_up_at = due + 1 day`, and the same 5-minute job asks "did it happen?". |

## 2. Easy capture

| Feature | How it works technically |
|---|---|
| **Voice notes** | Telegram delivers voice as an `.ogg` file. Download it and transcribe it with faster-whisper (runs locally, free) or a speech-to-text API. The text goes into the existing `chat_service.reply()`, and everything after that is already built. |
| **Photos and documents** | Telegram photo → a vision-capable model (a new `vision` task type in `models.yaml`) → a text description → the same pipeline. A bill photo becomes "Electricity bill ₹2,340 due 20 Nov", which extraction turns into a task. |

## 3. Grove understands your whole life

| Feature | How it works technically |
|---|---|
| **Long-term goals** | New tables: `goals` (title, target such as "1000 followers", cadence) and `goal_progress` (value, date). Extraction spots progress ("hit 960 today" → a progress row). A Sunday job compares progress with the target. |
| **People** | New `people` table: name, relation, birthday, `last_contact_at`. Extraction picks people out of conversation. A daily job checks for birthdays coming up and people you haven't spoken to in a while. |
| **Search across your past** | Memories already have vector search. Add Postgres full-text search over `messages`, wrapped as a `search_my_history` tool. "When did I last get my hair checked?" → the tool returns the matching message with its date. |
| **Weekly review** | Pure SQL over the last 7 days: tasks finished (`completed_at`), tasks that slipped (`due_at` passed while still open), and tasks pushed back several times. One model call turns that into "the UI task slipped 3 weeks; break it down?". |

## 4. Grove works while you're away

| Feature | How it works technically |
|---|---|
| **Overnight research** | "Research suit shops tonight" creates a task with `kind=background`. An Arq worker runs `AgentRunner` with the `web_search` (SearXNG) and `read_page` tools. The LangGraph checkpointer saves every step by `thread_id`, so if the server restarts at 3am the run carries on from the last step. The result is saved and sent at 8am. |
| **Email triage** | Gmail API with a read-only scope. A poller checks every 10 minutes, and new emails go to the extraction model, which sorts them into needs-reply, FYI, or ignore (a Pydantic schema). Drafting a reply is a read action. Sending is a write tool, so it hits `interrupt()` and you get Telegram buttons: ✅ Send / ❌ Skip. |
| **Calendar planning** | `calendar_free_slots` is a read tool; `create_event` is a write tool and always needs approval. |

## 5. Trust that grows step by step

This is what makes it safe to depend on.

| Feature | How it works technically |
|---|---|
| **Per-tool autonomy** | A `tool_permissions` table with `tool_name`, `approval_count`, and `auto_approve`. Before calling `interrupt()`, the agent checks `auto_approve`. After 10 approvals, Grove asks "stop asking for this one?". `/revoke` takes it back. |
| **Sentinel reviewer** | An extra LangGraph node that runs before any write tool. A different model sees your original request and the proposed action and returns `{safe: bool, reason}` (validated with Pydantic). If it is not safe, the action is blocked and you are told why. |
| **Weekly "what I did" report** | SQL over `audit_log`, which logs every tool call, summarised once a week. |

## 6. It gets better from you

| Feature | How it works technically |
|---|---|
| **Skills** | After a successful multi-step run, the model writes the steps to `grove_data/skills/<name>.md`. Their embeddings go into Postgres. For a similar request later, the matching skill is found and added to the prompt. |
| **Lessons** | 👍/👎 buttons write to a `feedback` table. A nightly job reviews the 👎 replies and writes short rules to `lessons.md`, which you can edit like `user.md`. |

## What is already built

- **Memory:** memories, preferences in `user.md`, and the tasks table.
- **Extraction:** it already finds tasks and completions, so every new feature that needs
  "understanding" is mostly a change to the extraction prompt plus one new table.
- **Telegram:** already connected, so every new feature can send to the owner.
- **Model router:** a new model type (vision, speech-to-text) is one line in `models.yaml`.

**Still missing:** the clock (Arq, Phase 4), the agent loop (LangGraph, Phase 3), and tools
(Phase 3). That is why Phases 3 and 4 matter so much. Once they exist, each feature above is
roughly a day or two of work.

## Interview summary

> "Grove's proactive features use an event-driven architecture. Cron jobs and external
> triggers start jobs that read structured memory in Postgres. Simple cases use a single LLM
> call. Complex ones use a LangGraph agent with a checkpointer, so long-running tasks survive
> restarts. Write actions go through an approval interrupt, an LLM safety reviewer, and
> permissions that are earned per tool. Every action is audit-logged."
