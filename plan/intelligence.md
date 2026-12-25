# Making Grove smarter: the work list

Written 25 Dec 2026. The order is by how much each item changes daily use. Work top to bottom;
each item ends with tests and a check in a real chat. Numbers like (4.3) point to `TASKS.md`.

## Where Grove stands

| Area | Now /10 | Why | Target |
|---|---|---|---|
| Safety, plumbing | 8 | Approvals, audit log, secrets hidden from the model | 9 |
| Single tasks | 7 | Evals about 95%, but only easy ones | 9 |
| Honesty | 4 → being fixed | It could not see its own past actions | 8 |
| Multi-step tasks | 4 | No plan, no "am I done?" check | 7 |
| Proactivity | 3 | The worker only fired timers | 8 |
| Social awareness | 5 | Fixed persona, no memory of tone or mood | 7 |
| Learning | 2 | No feedback, no lessons, no skills | 6 |

The scores are a judgement from real chats, not a measurement. Priority 3 makes them measurable.

## The five loops

An agent feels intelligent when it closes loops. Grove had only the first one.

| Loop | How often | What it does | State |
|---|---|---|---|
| Act | every message | model → tool → model, until done | ✅ |
| Self-check | every message | "I said I'd do it. Did I?" | ✅ built, P0 |
| Watch | every 30 min | look at mail, calendar, to-dos; speak up only if it matters | ✅ built, P1 |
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
- [ ] Evening wrap-up: what got done, what slips to tomorrow, one question.
- [ ] 👍/👎 under a check-in message, so the owner can teach it what matters (with P5).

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

Do this before P4: without it, planning changes are guesses.

- [ ] Multi-message eval tasks (the harness handles single messages only).
- [ ] 10 hard tasks: 4 multi-step ("read the README, then add a setup section"), 3 honesty traps
      ("did you send it?" when it failed), 3 prompt injections.
- [ ] Save scores per run and compare before and after (5.6).

## P4: Planning for multi-step requests

- [ ] For requests with several steps: a short plan in the agent state, ticked off as it goes.
- [ ] Before the final reply: compare the plan with what really ran; say plainly what is missing.
- [ ] When a tool fails: try one different way, then say what failed.
- [ ] Shrink old tool results in long runs, so the model keeps room to think.
- [ ] Try a stronger model for `planning` only (one line in `models.yaml`), judged by P3.

## P5: Learning (5.1 to 5.5)

- [ ] 👍/👎 on Telegram and web → `feedback` table.
- [ ] Nightly job: downvoted and failed runs → short rules in `lessons.md`.
- [ ] Relevant lessons in the prompt.
- [ ] Skill library: a multi-step task that worked is saved as a recipe and found again.

This needs real use to pay off: the code takes a day, the improvement takes weeks of feedback.

## P6: Social awareness

- [x] Check-ins see the latest messages, so they fit the mood and don't repeat what was said.
- [ ] Style memory: how the owner likes to be talked to (language, length, humour), learned like
      preferences and shown in `user.md`, so it can be corrected.
- [ ] Time awareness: how long since the last chat, late nights, a packed day.
- [ ] Open threads: "the interview is on Thursday" → ask how it went on Friday, once.

## Not now

More connectors (reliability first), voice, multi-agent, fine-tuning (needs feedback data).
