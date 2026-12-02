# Grove's data model: to-dos, schedules, memories (redesign plan)

Status: **built** (15 Nov 2026, task 4.2a in `TASKS.md`). Written the same day after a real
chat went wrong. Decisions are in section 8; where the build differs from the plan, see
section 9.

---

## 1. Why change it: what went wrong

Real examples from the owner's own data (13–15 Nov):

| What happened | Root cause in the design |
|---|---|
| "Go to market" saved 3 times, "Complete dues" twice | Two writers add tasks: the `set_reminder` tool **and** the background memory extractor. Neither knows about the other. |
| "Clear these all tasks" closed everything as **done**, silently, 2 s later | The extractor closes tasks in the background. The model's reply ("I've cleared them") was a guess, not a tool result. |
| "Greet me every day at 8 AM" → "Absolutely, every day!" → nothing | Nothing can repeat. The only daily thing (morning brief) is hard-coded in `worker.py`. |
| For 2 days every reply offered "a reminder at 8 AM" | Telegram is one endless conversation; the unfinished request stayed in the history and fed itself. |
| 2-day-old tasks were read out as "today's pending tasks" | A to-do and a reminder are the same row; old timed tasks look "pending" forever. |
| Every to-do with a date ("mirrors by Saturday") also pings at 9 AM | Having a due date automatically makes a task a reminder. |
| Memory says "Meteor 350", a task says "Moto 350"; "Owner went to market" + "plans to go to market at 1 PM" + a task for it | Plans are saved both as memory events and as tasks; facts are only ever added, never corrected. |
| "Owner wants girls." saved as a permanent fact | No bar for what is worth remembering forever. |

**One sentence:** one `tasks` table is doing four jobs (to-do, reminder, scheduled job, and,
from Phase 4, background goals), and two different writers change it.

---

## 2. The new model: one table per idea

```
            OWNER'S WORLD                         GROVE'S CLOCK
  ┌──────────────┐   ┌───────────┐       ┌──────────────┐   ┌───────────────┐
  │   todos      │   │ memories  │       │  schedules   │──▶│ schedule_runs │
  │ things I do  │   │ what Grove│       │ things that  │   │ every time it │
  │              │◀──│ knows     │       │ happen at a  │   │ fired (log)   │
  └──────────────┘   └───────────┘       │ time, maybe  │   └───────────────┘
         ▲  optional link: "remind me     │ repeating    │
         └──────── about to-do #12" ──────┤              │
                                          └──────────────┘
  user.md: About me + preferences (owner edits)    jobs (Phase 4): long background work
```

### 2.1 `todos`: things the **owner** does

| Column | Type | Notes |
|---|---|---|
| id | bigint | |
| user_id | FK users | |
| title | str(300) | "Buy dome mirrors for Meteor 350" |
| notes | text, null | optional details |
| due_text | str(100), null | as said: "by Saturday" |
| due_on | date, null | worked out in code |
| due_at | timestamptz, null | only if a time was said ("Friday 5pm") |
| status | open / done / dropped | "clear them" → **dropped**, not done |
| source_message_id | FK messages, null | where it came from |
| created_at, updated_at, closed_at | | |

- A due date does **not** create a reminder. "Remind me" is a separate, explicit schedule.
- A to-do more than 1 day overdue is shown as **overdue**, never as "today's".

### 2.2 `schedules`: things that **happen at a time**, once or repeating

| Column | Type | Notes |
|---|---|---|
| id | bigint | |
| user_id | FK users | |
| kind | reminder / action / brief | reminder = "⏰ X"; action = Grove does X; brief = morning brief |
| title | str(300) | shown in `/reminders` and `/schedules` |
| instruction | str(1000), null | for `action`: what Grove should do |
| todo_id | FK todos, null | "remind me about #12": the ⏰ has a "done" button |
| when_text | str(100) | as said: "every day at 8am" |
| repeat | str(50), null | null = once; `daily`, `weekdays`, `weekly:mon,thu`, `every:2h` |
| time_of_day | time, null | for repeats: 08:00 |
| next_run_at | timestamptz, null | the **only** thing the worker looks at; null when finished |
| status | active / paused / finished / cancelled | |
| created_at, updated_at | | |

- The morning brief becomes a normal row (kind = brief, repeat = daily, 08:00). The owner can
  say "move my brief to 7" or `/drop` it; no code or `.env` change.
- Repeat rules are worked out **in code** (like due dates now), never by the model.

### 2.3 `schedule_runs`: one row per firing

| Column | Type | Notes |
|---|---|---|
| id | bigint | |
| schedule_id | FK schedules | |
| due_at | timestamptz | which occurrence this is |
| status | sent / failed / skipped | skipped = too late (worker was off) |
| message_id | FK messages, null | what was sent |
| error | text, null | |
| created_at | | |

- **Unique (schedule_id, due_at)**: the database itself guarantees each occurrence fires once,
  even with two workers or a crash mid-run. This is also the idempotency key (task 4.7).
- Gives a history: "did my 8 AM brief go out yesterday?"

### 2.4 `memories`: what Grove **knows** (facts only)

Same table, stricter rules:

| Change | Why |
|---|---|
| Add `updated_at`, `superseded_by` (FK memories, null) | "Meteor 350" replaces "Moto 350" instead of both living on |
| Add `last_used_at` | later: forget facts never used in months |
| `kind`: fact / event; **plans are never memories** | "plans to go to market at 1 PM" is a to-do or nothing |
| A higher bar | lasting facts about the owner's life, people, work, places; not moods, one-off wishes, or chat |

### 2.5 Unchanged

- `user.md`: About me (owner writes) + learned preferences.
- `users`, `conversations`, `messages`, `approvals`, `audit_log`.
- Goals Grove keeps working on (Phase 4.3, later): **no separate `jobs` table** (changed 25 Nov).
  A goal is an `action` schedule plus a `notes` column (what it learned between runs), a
  `paused` status, and tools to stay quiet or finish itself. A separate table only if work ever
  needs hours of steps between checkpoints.

---

## 3. Who is allowed to write what (one writer per table)

| Table | Written by | How the owner sees it happened |
|---|---|---|
| todos | **chat tools only**: `add_todo`, `complete_todo`, `drop_todo` | the tool result, in the same reply |
| schedules | **chat tools only**: `set_reminder`, `schedule_action`, `change_schedule`, `cancel_schedule` | exact time confirmed in the reply |
| schedule_runs | worker only | `/schedules` shows last run |
| memories | background extractor only | `/memory` |
| user.md preferences | background extractor only | `/memory` |

The extractor **stops creating or closing to-dos**. That one change removes the duplicates and
the silent "cleared" problem: a to-do changes only when a tool runs in the visible reply, and
the tool result tells the model exactly what happened.

---

## 4. Conversations: no more endless history

- If the owner hasn't messaged for **6 hours**, the next message starts a new conversation.
- Long-term knowledge still comes along: memories, to-dos, schedules and user.md are always in
  the prompt. Only the word-for-word chat is left behind.
- `/new` still works any time.

---

## 5. Telegram commands

| Command | Shows |
|---|---|
| `/todos` (alias `/tasks`) | open to-dos, overdue marked |
| `/reminders` | active reminders, 🔁 for repeating, next time |
| `/schedules` | Grove's jobs + the morning brief, 🔁 + next time + last result |
| `/done <n>` | finish a to-do |
| `/drop <n>` | drop a to-do or cancel a schedule (numbers are prefixed: `t12`, `s4`) |
| `/memory`, `/forget` | unchanged |

---

## 6. Moving the existing data

One Alembic migration:

1. Rename `tasks` → `todos`; `due` → `due_text`; add `due_on`, `notes`; status `cancelled` → `dropped`.
2. Create `schedules` + `schedule_runs`.
3. For every open row with `instruction` → an `action` schedule (and remove the to-do).
4. For every open row with `due_at` and no `reminded_at` → a `reminder` schedule linked to the to-do.
5. Insert the morning brief row from `MORNING_BRIEF_HOUR`.
6. Drop `tasks.instruction` and `tasks.reminded_at`.

Down-migration is provided, and tested on a copy of the real database first.

---

## 7. Build order (each step: tests + working state)

1. **Tables + migration** (section 2 and 6), `TodoService` + `ScheduleService`.
2. **Repeat rules in code**: `next_occurrence(rule, after, timezone)`, fully unit-tested
   (daily, weekdays, weekly on days, every N hours, DST-free IST).
3. **Tools**: to-do tools; reminder/action tools take `repeat`; `change_schedule`, `cancel_schedule`.
4. **Worker**: claims due `schedule_runs` with the unique key; computes `next_run_at`; skips
   (and logs) occurrences more than 6 h late; brief becomes a schedule.
5. **Extractor**: stops touching to-dos; facts can supersede old facts; stricter prompt.
6. **Conversation gap** (section 4).
7. **Telegram commands** (section 5) + prompt rules: "never promise without a tool; if a tool
   fails, say plainly what is not possible".
8. Clean the current bad data (duplicates, "Moto 350", "wants girls") with the owner.

Fits in Phase 4, **before** 4.3 (jobs), because 4.3 would otherwise add even more columns to
the overloaded `tasks` table.

---

## 8. Decisions (owner, 15 Nov 2026)

1. **Grove notices to-dos by itself**, visibly: "I have to finish the demo by Friday" → the
   model calls `add_todo` in the reply and says "Added to your to-dos: Finish the demo (Fri)".
   The background extractor never touches to-dos.
2. **Event memories stay** ("Owner had an interview on 3 Nov"), searchable, and out of the
   prompt after 30 days. Plans are never memories; they are to-dos or nothing.
3. **Conversation gap: 6 hours** without a message starts a fresh conversation.

---

## 9. As built: where it differs from the plan

| Plan said | Built | Why |
|---|---|---|
| `schedules.time_of_day` column | Not needed | The next time keeps the clock time of the last one (`next_occurrence`). |
| `memories.superseded_by` | The old memory is **deleted** when a new fact names it in `replaces` | Simpler: no filter needed on every search, and the prompt only ever sees current facts. |
| `memories.last_used_at` | Not yet | Only useful once old facts are pruned; later. |
| `schedule_runs.message_id` | Not stored | The run's status and error are what `/schedules` and debugging need. |
| A one-time schedule gets `next_run_at = NULL` | Kept, status `finished` | Shows when it ran. |

Code map:
- `grove/memory/dates.py`: time words, Hinglish, repeat rules (`split_repeat`, `next_occurrence`).
- `grove/memory/todos.py`: `TodoService`. `grove/memory/schedules.py`: `ScheduleService`, `claim_due`.
- `grove/tools/builtin/planner.py`: `add_todo`, `complete_todo`, `drop_todo`, `set_reminder`,
  `schedule_action`, `move_schedule`, `cancel_schedule`.
- `grove/workers/worker.py`: one job every minute, `run_due_schedules`.
- Migration `16af5a035e37`: moves old `tasks` rows (to-dos keep their numbers), then drops `tasks`.
