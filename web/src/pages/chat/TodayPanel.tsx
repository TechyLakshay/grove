import { useState } from 'react';
import { Link } from 'react-router-dom';
import { completeTodo, errorMessage, getMemories } from '../../api/client';
import type { Today, Todo } from '../../api/types';
import { useAppData } from '../../app/appData';
import { capitalize, firstLine, formatWhen } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';

const WAITING_LIMIT = 4;
const COMING_UP_LIMIT = 4;
const PINNED_LIMIT = 3;

/** The panel next to the chat: what waits, what Grove remembers, and the day ahead. */
export function TodayPanel() {
  const { today } = useAppData();
  return (
    <aside aria-label="Your day" className="today">
      {today.status === 'ready' && <TodayContent today={today.data} />}
      {today.status === 'loading' && <p className="today__note">Loading your day…</p>}
      {today.status === 'error' && (
        <p className="today__note" role="alert">
          Couldn't load today. {today.message}
        </p>
      )}
    </aside>
  );
}

function TodayContent({ today }: { today: Today }) {
  return (
    <>
      <Waiting today={today} />
      <Remembers />
      <ComingUp today={today} />
      <DueTodos todos={today.todos_due} />
    </>
  );
}

function Waiting({ today }: { today: Today }) {
  const waiting = today.pending_approvals;
  return (
    <section className="card today__card">
      <h2>Waiting for you</h2>
      {waiting.length === 0 && <p className="today__note">Nothing needs your OK.</p>}
      <ul>
        {waiting.slice(0, WAITING_LIMIT).map((approval) => (
          <li key={approval.id}>
            {approval.app} · {firstLine(approval.summary)}
          </li>
        ))}
      </ul>
      {waiting.length > 0 && <Link to="/approvals">See all</Link>}
    </section>
  );
}

function Remembers() {
  const memories = useLoad(getMemories);
  const pinned = memories.status === 'ready' ? memories.data.filter((item) => item.pinned) : [];
  return (
    <section className="card today__card">
      <h2>Grove remembers</h2>
      {pinned.length === 0 && (
        <p className="today__note">Pinned memories show here in every chat.</p>
      )}
      <ul>
        {pinned.slice(0, PINNED_LIMIT).map((memory) => (
          <li key={memory.id}>{memory.content}</li>
        ))}
      </ul>
      <Link to="/memories">Manage memories</Link>
    </section>
  );
}

function ComingUp({ today }: { today: Today }) {
  const planned = today.upcoming.filter((schedule) => schedule.next_run_at !== null);
  return (
    <section className="card today__card">
      <h2>Coming up</h2>
      {planned.length === 0 && <p className="today__note">Nothing is scheduled.</p>}
      {planned.slice(0, COMING_UP_LIMIT).map((schedule) => (
        <p key={schedule.id} className="today__event">
          <span>{formatWhen(schedule.next_run_at as string, new Date(today.now))}</span>
          {schedule.title}
        </p>
      ))}
    </section>
  );
}

function DueTodos({ todos }: { todos: Todo[] }) {
  return (
    <section className="card today__card">
      <h2>Due today</h2>
      {todos.length === 0 && <p className="today__note">Nothing due today.</p>}
      {todos.map((todo) => (
        <DueTodo key={todo.id} todo={todo} />
      ))}
    </section>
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
