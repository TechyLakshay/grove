import { useState, type FormEvent } from 'react';
import { addTodo, completeTodo, dropTodo, errorMessage, getTodos } from '../../api/client';
import type { Todo } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { useAppData } from '../../app/appData';
import { Chip, EmptyState, ErrorNote, Skeleton } from '../../components/ui';
import { capitalize, formatShortDate, localDayKey } from '../../lib/format';
import { useLoad, type Loaded } from '../../lib/useLoad';
import { groupOf, groupTodos } from './groupTodos';
import './TodosPage.css';

const loadOpen = (signal: AbortSignal) => getTodos('open', signal);
const loadClosed = (signal: AbortSignal) => getTodos('closed', signal);

type Tab = 'open' | 'closed';

/** Open to-dos grouped by when they are due, plus the done and dropped ones. */
export function TodosPage() {
  const open = useLoad(loadOpen);
  const closed = useLoad(loadClosed);
  const [tab, setTab] = useState<Tab>('open');
  const { refresh } = useAppData();

  /** Moves a to-do from the open list to the closed one after it was done or dropped. */
  function closeTodo(updated: Todo) {
    open.update((todos) => todos.filter((todo) => todo.id !== updated.id));
    closed.update((todos) => [updated, ...todos]);
    refresh();
  }

  return (
    <PageFrame title="To-dos">
      <div className="page-intro">
        <div>
          <h1 className="page-title">To-dos</h1>
          <p className="page-lead">
            Things you said you'd do. Grove picks them up from chat and nudges you.
          </p>
        </div>
        <div role="tablist" aria-label="Show" className="segmented page-intro__aside">
          <TabButton
            tab="open"
            current={tab}
            onSelect={setTab}
            label="Open"
            count={countOf(open)}
          />
          <TabButton
            tab="closed"
            current={tab}
            onSelect={setTab}
            label="Done"
            count={countOf(closed)}
          />
        </div>
      </div>
      <AddTodoForm
        onAdded={(todo) => {
          open.update((todos) => [...todos, todo]);
          refresh();
        }}
      />
      <div
        role="tabpanel"
        aria-label={tab === 'open' ? 'Open to-dos' : 'Done to-dos'}
        className="todo-panel"
      >
        {tab === 'open' ? (
          <OpenTodos open={open} onClosed={closeTodo} />
        ) : (
          <ClosedTodos closed={closed} />
        )}
      </div>
    </PageFrame>
  );
}

function countOf(list: Loaded<Todo[]>): number | null {
  return list.status === 'ready' ? list.data.length : null;
}

type TabButtonProps = {
  tab: Tab;
  current: Tab;
  onSelect: (tab: Tab) => void;
  label: string;
  count: number | null;
};

function TabButton({ tab, current, onSelect, label, count }: TabButtonProps) {
  return (
    <button type="button" role="tab" aria-selected={tab === current} onClick={() => onSelect(tab)}>
      {count === null ? label : `${label} · ${count}`}
    </button>
  );
}

function AddTodoForm({ onAdded }: { onAdded: (todo: Todo) => void }) {
  const [title, setTitle] = useState('');
  const [dueText, setDueText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (title.trim() === '') return;
    setBusy(true);
    setError(null);
    try {
      onAdded(await addTodo(title.trim(), dueText.trim() === '' ? null : dueText.trim()));
      setTitle('');
      setDueText('');
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="todo-add">
      <form className="pill-form" onSubmit={submit}>
        <label htmlFor="new-todo" className="sr-only">
          New to-do
        </label>
        <input
          id="new-todo"
          placeholder="Add a to-do, e.g. renew passport"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
        <label htmlFor="new-todo-due" className="sr-only">
          When it's due (optional)
        </label>
        <input
          id="new-todo-due"
          className="todo-add__due"
          placeholder="When? e.g. Friday"
          value={dueText}
          onChange={(event) => setDueText(event.target.value)}
        />
        <button type="submit" className="btn-primary" disabled={busy || title.trim() === ''}>
          {busy ? 'Adding…' : 'Add'}
        </button>
      </form>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function OpenTodos({ open, onClosed }: { open: Loaded<Todo[]>; onClosed: (todo: Todo) => void }) {
  if (open.status === 'loading') return <Skeleton rows={4} label="Loading to-dos" />;
  if (open.status === 'error') return <ErrorNote message={open.message} onRetry={open.reload} />;
  if (open.data.length === 0)
    return <EmptyState>No to-dos. Tell Grove what you need to do.</EmptyState>;
  const todayKey = localDayKey(new Date());
  return (
    <>
      {groupTodos(open.data, todayKey).map((group) => (
        <section key={group.name} className="todo-group">
          <h2
            className={
              group.name === 'overdue' ? 'section-label todo-group__late' : 'section-label'
            }
          >
            {group.name}
          </h2>
          {group.todos.map((todo) => (
            <OpenTodoRow key={todo.id} todo={todo} todayKey={todayKey} onClosed={onClosed} />
          ))}
        </section>
      ))}
    </>
  );
}

function OpenTodoRow({
  todo,
  todayKey,
  onClosed,
}: {
  todo: Todo;
  todayKey: string;
  onClosed: (todo: Todo) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function close(action: (id: number) => Promise<Todo>) {
    setBusy(true);
    setError(null);
    try {
      onClosed(await action(todo.id));
    } catch (caught) {
      setError(errorMessage(caught));
      setBusy(false);
    }
  }

  return (
    <div className="todo-row card">
      <input
        type="checkbox"
        checked={busy}
        disabled={busy}
        aria-label={`Mark done: ${todo.title}`}
        onChange={() => close(completeTodo)}
      />
      <div className="todo-row__text">
        <div className="todo-row__title">{todo.title}</div>
        <div className="todo-row__note">
          {todo.notes ?? `Added ${formatShortDate(todo.created_at)}`}
        </div>
        {error && (
          <p className="inline-error" role="alert">
            {error}
          </p>
        )}
      </div>
      <DueChip todo={todo} todayKey={todayKey} />
      <button
        type="button"
        className="btn-small"
        disabled={busy}
        aria-label={`Drop: ${todo.title}`}
        onClick={() => close(dropTodo)}
      >
        Drop
      </button>
    </div>
  );
}

function DueChip({ todo, todayKey }: { todo: Todo; todayKey: string }) {
  if (todo.due_label === null) return null;
  const label = capitalize(todo.due_label);
  const group = groupOf(todo, todayKey);
  if (group === 'overdue') return <Chip tone="bad">Due {todo.due_label}</Chip>;
  if (group === 'today') return <Chip tone="ok">{label}</Chip>;
  return <Chip tone="plain">{label}</Chip>;
}

function ClosedTodos({ closed }: { closed: Loaded<Todo[]> }) {
  if (closed.status === 'loading') return <Skeleton rows={4} label="Loading done to-dos" />;
  if (closed.status === 'error')
    return <ErrorNote message={closed.message} onRetry={closed.reload} />;
  if (closed.data.length === 0)
    return <EmptyState>Nothing done yet. Finished to-dos show up here.</EmptyState>;
  return (
    <section className="todo-group">
      {closed.data.map((todo) => (
        <div key={todo.id} className="todo-row card todo-row--closed">
          <div className="todo-row__text">
            <div className="todo-row__title">{todo.title}</div>
            <div className="todo-row__note">
              {todo.closed_at
                ? `${todo.status === 'done' ? 'Done' : 'Dropped'} ${formatShortDate(todo.closed_at)}`
                : ''}
            </div>
          </div>
          <Chip tone={todo.status === 'done' ? 'ok' : 'plain'}>
            {todo.status === 'done' ? 'Done' : 'Dropped'}
          </Chip>
        </div>
      ))}
    </section>
  );
}
