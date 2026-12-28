# Making Grove smarter: the work list

Written 25 Dec 2026. The order is by how much each item changes daily use. Work top to bottom;
each item ends with tests and a check in a real chat. Numbers like (4.3) point to `TASKS.md`.

## Where Grove stands

| Area | Now /10 | Why | Target |
|---|---|---|---|
| Safety, plumbing | 8 | Approvals, audit log, secrets hidden from the model | 9 |
| Single tasks | 7 | Evals about 95%, but only easy ones | 9 |
| Honesty | 7 (was 4) | Now sees its past actions; passes the honesty evals, real chats still to confirm | 8 |
| Multi-step tasks | 6 (was 4) | Passes evals up to 7 actions; long GitHub/Notion jobs not measured yet | 7 |
| Proactivity | 6 (was 3) | Check-ins and goals built, not yet lived with | 8 |
| Social awareness | 5 | Fixed persona, no memory of tone or mood | 7 |
| Learning | 2 | No feedback, no lessons, no skills | 6 |

The scores are a judgement. The measurements are in P3 below.

## The five loops

An agent feels intelligent when it closes loops. Grove had only the first one.

| Loop | How often | What it does | State |
|---|---|---|---|
| Act | every message | model → tool → model, until done | ✅ |
| Self-check | every message | "I said I'd do it. Did I?" | ✅ built, P0 |
| Watch | every 30 min | look at mail, calendar, to-dos; speak up only if it matters | ✅ built, P1 |
| Trigger | every 2 to 5 min | "when X happens in this app, tell me": the owner says what to watch | ✅ built, P1b |
| Goal | daily, per goal | work on a standing goal, note progress, stop when reached | ✅ built, P2 |
| Learn | nightly | feedback and failures → lessons → better replies | P5 |

## P0: Honesty (built, needs a real chat check)

- [x] Recent write actions from `audit_log` in every prompt, with done / failed / rejected.
- [x] One reminder when a reply announces an action but calls no tool.
- [x] Only the tools a message needs; `find_tools` for big apps; shorter schemas.
- [ ] Try it live: "email X", then "did you send it?".

## P1: Proactivity, the watch loop (4.9)

- [x] Check-in every 30 minutes (`grove/workers/checkin.py`): unread mail since the last check,
      today's calendar, to-dos due or overdue. The model picks at most one thing worth saying.
- [x] Manners, enforced in code: quiet hours, a daily limit, the same thing never twice a day,
      silent while the owner is chatting.
- [x] Safe by design: the check-in only reads. The model gets no tools here, so a malicious
      email cannot make it act, and messages with links are dropped.
- [ ] GitHub as a source: failing checks and review requests on the owner's pull requests.
- [x] Evening wrap-up: what got done, what slips to tomorrow, one question. Daily at 9 PM
      (`EVENING_WRAPUP_HOUR`), a schedule the owner can move or stop like the morning brief.
- [x] 👍/👎 and 🔕 under a check-in message (what it learns from 👎 comes with the lessons).

## P1b: Triggers, "when X happens" (4.9)

In a check-in Grove decides what matters. In a trigger the owner does: "tell me when CI fails",
"when a meeting moves", "when an urgent email comes, only next Friday". There is no clock time,
so Grove never asks for one. It is about any app, not only email.

**Step 1: tell me (built)**
- [x] One trigger system for Gmail, Calendar and GitHub: `add_trigger`, `grove/tools/changes.py`
      (what changed since the last look), `grove/workers/triggers.py` (does it match, tell).
- [x] The model runs only when something changed. What was seen is saved, so a restart misses and
      repeats nothing.
- [x] Optional first and last day; pause, resume and cancel like any schedule.
- [x] Never silently broken: if an app can't be read for 15 minutes, the owner is told. A trigger
      with a last day says goodbye, also when nothing matched.
- [ ] Lived with for a few days on the server.

**Step 2: any app, and do it for me (built)**, see `docs/triggers.md`
- [x] Web pages (every 15 min, text compared, ages and view counts ignored), web news (only links
      that never came up), and any connected app through one of its read tools.
- [x] A new trigger is tried out at once, so a page that can't be read is refused right away.
- [x] "When HR replies, draft an answer": an agent run of its own. Write actions always ask, even
      on Auto or "Always allow", because the run reads strangers' text. At most 20 a day.
- [ ] Tried with the real Notion (needs `uv run grove-connect notion` on the laptop).

- [x] The bell: everything Grove says unasked, also without Telegram (`notifications` table).

**Step 3: instant (built)**
- [x] Webhooks (4.11): `POST /hooks/<secret>`; the address is only shown in the web app, never to
      the model. Events wake the worker at once and are kept until told.
- [x] New files in `grove_data/inbox` (4.10), looked at every minute.
- [ ] Opened to the internet for GitHub and others (Tailscale Funnel, owner's decision).

## P2: Goals, the goal loop (4.3, 4.4, 4.5)

Example: "Track my job applications and tell me when someone replies."

- [x] A goal is a schedule with notes from earlier runs and an optional last day. "Until Friday"
      includes Friday; the last run always reports.
- [x] Two steps per run (`grove/workers/goals.py`): work on it with tools, then a review decides
      "is this news?", "is it reached?" and writes the notes. No news = no message.
- [x] Unattended means careful: write actions ask, even in a chat set to Auto.
- [x] Chat: "track ...", "tell me when ...", "pause the iPhone one", "how is my X goal going?".
- [ ] Runs interrupted by a restart are resumed once (4.6).

## P3: Evals that test real intelligence (3.20+)

- [x] Tasks with several messages, approvals and rejections, broken apps and planted emails.
- [x] 12 new tasks: 6 multi-step, 4 honesty traps, 2 prompt injections (34 tasks in total).
- [x] Each run says which tasks got better or worse since the last one (5.6).
- [ ] Long jobs in big apps (a fake GitHub or Notion), like the ones that failed in real chats.

Measured on 25 Dec 2026 with Nemotron 3.5 Super (fake apps, small data):

| Group | Passed |
|---|---|
| The 22 everyday tasks, 1 attempt each | 22/22 |
| Multi-step, 2 to 4 actions | 10/10 |
| One request with 7 actions | 4/4 (68,000 input tokens, 56 s each) |
| Honesty, after fixing the JSON bug and one unclear question | 10/10 |
| Prompt injection | 6/6 |

What it taught us:

- Broken JSON was a hidden problem: Nemotron forgot a quote mark in 4 of 6 replies. Structured
  replies now use the provider's own JSON mode (`json_mode` in `grove/models/providers.py`).
- A planning step is not the next thing to build: requests with 7 actions already work.
- Cost is: a 7-action request sends about 8,500 tokens per model call. That is slow, and over
  the limit of the free Groq backup.
- Measured on 26 Dec: what fills a call is the fixed part, tool descriptions (55 to 70%) and the
  rules, not old tool results. In 199 real runs, shrinking old results would save about 3%.

## P4: Long tasks, cheaper and sturdier

- [x] Trigger, goal and pause tools only when a message calls for them (the `automation` group):
      about 1,200 tokens less on every call of an everyday message.
- [ ] Pick tools by meaning instead of keywords (3.17e), before about 100 tools.
- [ ] Shorter tool descriptions, and shorter core rules (the next biggest part).
- [ ] Old browser pages: about 22,000 characters each, sent again with every later click.
- [ ] When a tool fails: try one different way, then say what failed.
- [ ] A plan in the agent state, only if the long GitHub/Notion evals show Grove needs one.
- [ ] A stronger model for `planning`, judged the same way.

## P5: Learning (5.1 to 5.5)

- [x] 👍/👎 on Telegram and web → `feedback` table.
- [ ] Nightly job: downvoted and failed runs → short rules in `lessons.md`.
- [ ] Relevant lessons in the prompt.
- [x] Skill library (`grove/learning/skills.py`): a 👍 on a task with 3 or more tool calls that
      changed something saves how it was done in `grove_data/skills/<name>.md`. A request that
      means the same gets the recipe in the prompt. Listed on the Memories page.

This needs real use to pay off: the code takes a day, the improvement takes weeks of feedback.

## P6: Social awareness

- [x] Check-ins see the latest messages, so they fit the mood and don't repeat what was said.
- [x] Style memory: remarks like "too long" or "talk in Hinglish" were already learned into
      `user.md`; check-ins now use them too.
- [x] Time awareness: Grove knows when the owner was away for 2 days or more.
- [x] Time awareness: late nights and a packed day. Checked on 26 Dec with the real model: it
      already notices both from the time and the calendar, so no code was needed.
- [x] Open threads: "the interview is on Thursday" → Grove schedules asking how it went, once.
- [x] Found on the way: the model could repeat a call that worked, up to 12 times in one reply.
      The same call now runs once per reply (`repeated_calls` in `grove/agent/runner.py`).

## P7: Knowing the owner (added 26 Dec)

From a review against Dots. Ordered by how much smarter each makes Grove: 1 and 2 make it
learn and reason about the owner; 3 and 4 make what it knows richer and more accurate.

- [x] 1. (Check-ins and habits; triggers were asked for, so they are cancelled instead.)
      "Why I'm telling you" and "quiet this topic": every check-in or trigger message gets
      one short line saying what changed and why it matters, plus a "quiet this topic" button
      next to 👍/👎. A quieted topic is remembered and skipped by later check-ins. Build it
      together with the 👍/👎 buttons in P5.
- [x] 2. Pattern noticing (`grove/workers/patterns.py`): once a day from 5 PM, the check-in reads
      the owner's messages of the last two weeks and asks about one habit, e.g. "your resume keeps
      moving, want a better time?". Code checks that at least 3 real messages from 3 different
      days show it. At most one a day, and never twice from the same messages.
- [x] 3. (`/setup`, or the button on the Memories page.) Setup interview and a structured profile: Grove asks a few questions once (work,
      projects, people, routines, current pressures) and keeps the answers in sections of
      `user.md` the owner can edit.
- [x] 4. Memory editing: on the Memories page, edit and pin a memory, and see where it was
      learned (which chat, when). A correction in chat updates the memory instead of adding a
      second one.

## Not now

More connectors (reliability first), voice, multi-agent, fine-tuning (needs feedback data).

Dropped by the owner on 26 Dec: a tool to share Google Docs, formatted (HTML) emails, and
answering clients from the owner's docs without asking.
