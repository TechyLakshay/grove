// The shapes of Grove's web API (grove/api/web.py). The server's Pydantic response models
// list exactly these fields; nothing else ever leaves the server (no tokens, keys or settings).
// Times are ISO 8601 strings with a timezone.

export type Session = {
  authenticated: boolean;
  // False until the owner has run `uv run grove-web-password` once.
  password_set: boolean;
};

export type Appearance = {
  name: string; // 1–20 characters
  kind: MascotKind;
  color: string; // "#RRGGBB"
};

export type MascotKind =
  | 'sprout'
  | 'acorn'
  | 'mushroom'
  | 'firefly'
  | 'cactus'
  | 'pebble'
  | 'fox'
  | 'owl'
  | 'frog'
  | 'bunny';

export type Conversation = {
  id: number;
  channel: 'telegram' | 'api' | 'web' | string;
  title: string; // first owner message, shortened; "New chat" if empty
  auto_approve: boolean; // the chat's Ask / Auto switch: true = actions run without asking
  updated_at: string;
};

export type Vote = 'up' | 'down';

export type ChatMessage = {
  id: number;
  // 'scheduled': a job the owner set up earlier that Grove ran (content = its instruction).
  role: 'user' | 'assistant' | 'scheduled';
  content: string; // plain text / Markdown from the model: render without raw HTML
  created_at: string;
  vote: Vote | null; // the owner's 👍 or 👎 on it
  quiet: boolean | null; // a check-in: is its topic silenced? null: not a check-in
};

/** An action as a title and rows. Grove's own tools have a sentence in `text` instead of rows. */
export type ActionCard = {
  title: string; // "Send an email"
  app: string; // "Gmail"
  fields: { label: string; value: string; is_long: boolean }[];
  text: string | null;
};

export type ApprovalItem = {
  id: number;
  conversation_id: number;
  app: string; // "Gmail", "Google Calendar", "Browser", "Grove", ...
  tool_name: string;
  summary: string; // the same text as the Telegram ✅/❌ card
  card: ActionCard;
  status: 'pending' | 'approved' | 'rejected' | 'expired' | string;
  created_at: string;
  decided_at: string | null;
  can_always_allow: boolean; // false: every such action asks, so the button is hidden
};

/** A tool set to "Always allow": it runs without an approval card. */
export type AllowedTool = {
  name: string;
  app: string; // "Gmail", "To-dos", ...
  action: string; // "send", "add todo", ...
};

export type Todo = {
  id: number;
  title: string;
  notes: string | null;
  status: 'open' | 'done' | 'dropped';
  due_label: string | null; // e.g. "today", "tomorrow 5 PM", "Fri 18 Dec"
  due_on: string | null; // YYYY-MM-DD
  overdue: boolean;
  created_at: string;
  closed_at: string | null;
};

export type ScheduleItem = {
  id: number;
  kind: 'reminder' | 'action' | 'brief' | 'wrapup' | 'goal' | 'trigger';
  title: string;
  when_text: string; // as the owner said it, e.g. "every day at 8"
  repeat: string | null;
  next_run_at: string | null;
  status: 'active' | 'paused' | 'finished' | 'cancelled';
  last_run: { status: string; finished_at: string | null } | null;
  is_webhook: boolean; // other programs can send events to its secret address
};

// What Grove told the owner unasked: triggers, reminders, finished jobs.
export type BellItem = {
  id: number;
  text: string;
  conversation_id: number | null; // null when that chat was deleted
  created_at: string;
  is_read: boolean;
};

export type Bell = { unread: number; items: BellItem[]; worker_running: boolean };

export type ActivityItem = {
  id: number;
  created_at: string;
  app: string; // "Gmail", "Web search", "Browser", "To-dos", ...
  action: string; // readable tool name, e.g. "gmail search"
  access: 'read' | 'internal' | 'write';
  status: 'ok' | 'error' | 'rejected' | 'waiting' | string;
  duration_ms: number;
};

export type MemoryItem = {
  id: number;
  content: string;
  kind: string; // "semantic" (fact) | "episodic" (event) | ...
  created_at: string;
  pinned: boolean; // Grove sees pinned memories in every chat
  conversation_id: number | null; // the chat it was learned in, if it still exists
};

/** A recipe Grove wrote down for a task the owner liked. */
export type Skill = { id: string; name: string; when: string; steps: string[] };

export type Profile = {
  about: string; // the owner's own "About me" text from user.md
  preferences: { key: string; value: string }[]; // learned preferences (read-only here)
};

export type Connector = {
  name: string; // "google", "calculator"
  description: string;
  state: 'connected' | 'failed' | 'disabled';
  tools: { name: string; read_only: boolean }[];
};

export type Health = {
  status: 'ok' | 'unhealthy';
  database: string;
  redis: string;
  worker: string;
};

export type Today = {
  now: string;
  appearance: Appearance;
  todos_due: Todo[]; // overdue and due today
  open_todo_count: number;
  pending_approvals: ApprovalItem[];
  upcoming: ScheduleItem[]; // next few schedules
};

// POST /api/chat and POST /api/approvals/{id} stream Server-Sent Events:
//   event: conversation  data: {"conversation_id": 12}
//   event: token         data: "text piece"            (JSON string)
//   event: attachment    data: {"caption": "..."}
//   event: approval      data: {"approval_id": 5, "summary": "...", "card": {...}}
//   event: done          data: {"conversation_id": 12}
// A stream that ends without `done` failed part way.
export type StreamEvent =
  | { event: 'conversation'; data: { conversation_id: number } }
  | { event: 'token'; data: string }
  | { event: 'attachment'; data: { caption: string } }
  | { event: 'saved'; data: { message_id: number } }
  | {
      event: 'approval';
      data: { approval_id: number; card: ActionCard; can_always_allow: boolean };
    }
  | { event: 'done'; data: { conversation_id: number } };

// Every request that changes something (POST, PUT, DELETE) must send this header; the server
// refuses changing requests without it (cross-site request forgery check).
export const CSRF_HEADER = 'X-Grove-Request';
export const CSRF_VALUE = '1';
