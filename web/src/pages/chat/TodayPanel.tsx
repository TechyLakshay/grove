import { useState } from 'react';
import { Link } from 'react-router-dom';
import { completeTodo, errorMessage } from '../../api/client';
import type { Today, Todo } from '../../api/types';
import { useAppData } from '../../app/appData';
import {
  formatClock,
  formatLongDate,
  formatRelative,
  capitalize,
  firstLine,
  plural,
} from '../../lib/format';

const WAITING_LIMIT = 4;

/** The dark "Today" panel next to the chat: up next, approvals waiting, to-dos due. */
export function TodayPanel() {
  const { today } = useAppData();
  return (
    <aside aria-label="Your day" className="today">
      <div className="today__stars" aria-hidden="true" />
      <div className="today__content">
        {today.status === 'ready' && <TodayContent today={today.data} />}
        {today.status === 'loading' && <p className="today__note">Loading your day…</p>}
        {today.status === 'error' && (
          <p className="today__note" role="alert">
            Couldn't load today. {today.message}
          </p>
        )}
      </div>
    </aside>
  );
}

function TodayContent({ today }: { today: Today }) {
  const now = new Date(today.now);
  return (
    <>
      <div>
        <div className="today__title">Today</div>
        <div className="today__subtitle">
          {formatLongDate(now)} · {plural(today.todos_due.length, 'to-do')} due ·{' '}
          {today.pending_approvals.length} waiting
        </div>
      </div>
      <UpNext today={today} now={now} />
      <Waiting today={today} />
      <DueTodos todos={today.todos_due} openCount={today.open_todo_count} />
    </>
  );
}

function UpNext({ today, now }: { today: Today; now: Date }) {
  const next = today.upcoming[0];
  return (
    <div className="today__next">
      <div className="today__label">Up next</div>
      {next === undefined || next.next_run_at === null ? (
        <div className="today__next-title">Nothing scheduled</div>
      ) : (
        <>
          <div className="today__next-title">
            {next.title} at {formatClock(next.next_run_at)}
          </div>
          <div className="today__next-note">
            {capitalize(formatRelative(next.next_run_at, now))} · {next.when_text}
          </div>
        </>
      )}
      <div className="today__open-count">
        {plural(today.open_todo_count, 'open to-do')} in total
      </div>
    </div>
  );
}

function Waiting({ today }: { today: Today }) {
  const waiting = today.pending_approvals;
  return (
    <div className="today__section">
      <div className="today__section-head">
        <span>Waiting for you</span>
        <Link to="/approvals">See all</Link>
      </div>
      {waiting.length === 0 && <p className="today__note">Nothing needs your OK.</p>}
      {waiting.slice(0, WAITING_LIMIT).map((approval) => (
        <div key={approval.id} className="today__waiting">
          <span className="today__dot" aria-hidden="true" />
          <span className="today__waiting-text">
            {approval.app} · {firstLine(approval.summary)}
          </span>
        </div>
      ))}
    </div>
  );
}

function DueTodos({ todos, openCount }: { todos: Todo[]; openCount: number }) {
  return (
    <div className="today__section">
      <div className="today__section-head">
        <span>To-dos</span>
        <span className="today__pill">Open {openCount}</span>
      </div>
      {todos.length === 0 && <p className="today__note">Nothing due today.</p>}
      {todos.map((todo) => (
        <DueTodo key={todo.id} todo={todo} />
      ))}
    </div>
  );
}

function DueTodo({ todo }: { todo: Todo }) {
  const { refresh } = useAppData();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function markDone() {
    setBusy(true);
    try {
      await completeTodo(todo.id);
      refresh();
    } catch (caught) {
      setError(errorMessage(caught));
      setBusy(false);
    }
  }

  const due = todo.due_label ? capitalize(todo.due_label) : 'Today';
  return (
    <label className="today__todo">
      <input type="checkbox" checked={busy} disabled={busy} onChange={markDone} />
      <span>
        <span className="today__todo-title">{todo.title}</span>
        <span
          className={todo.overdue ? 'today__todo-due today__todo-due--late' : 'today__todo-due'}
        >
          {todo.overdue ? `Late · ${due}` : due}
        </span>
        {error && <span className="today__todo-error">{error}</span>}
      </span>
    </label>
  );
}
