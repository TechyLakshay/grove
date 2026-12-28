import {
  Bookmark,
  Brain,
  CalendarClock,
  Check,
  ChartNoAxesColumn,
  CircleCheck,
  CircleX,
  Clock,
  Eye,
  ListChecks,
  Zap,
} from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  completeTodo,
  errorMessage,
  getActivity,
  getMemories,
  getSchedules,
  getTodos,
} from '../../api/client';
import type { ActivityItem, MemoryItem, ScheduleItem, Today, Todo } from '../../api/types';
import { useAppData } from '../../app/appData';
import { capitalize, formatRelative, formatWhen, plural, readableName } from '../../lib/format';
import { donePerDay } from '../../lib/progress';
import { useLoad, type LoadState } from '../../lib/useLoad';
import { PendingApprovals } from './PendingApprovals';
import { Stat, Tile } from './Tile';

const LIST_LIMIT = 4;
const PINNED_LIMIT = 3;
const HEAD_ICON = { size: 16, strokeWidth: 1.7, 'aria-hidden': true } as const;

const loadOpenTodos = (signal: AbortSignal) => getTodos('open', signal);
const loadLatestActivity = (signal: AbortSignal) => getActivity(LIST_LIMIT, null, signal);

/** Every card on Home, filled with Grove's own data. */
export function HomeCards({ today }: { today: Today }) {
  const memories = useLoad(getMemories);
  const now = new Date(today.now);
  return (
    <div className="home-grid">
      <div className="home-grid__main">
        <Stats today={today} memories={memories} now={now} />
        <PendingApprovals waiting={today.pending_approvals} />
        <div className="home-grid__pair">
          <ActiveWatches now={now} />
          <RecentActivity now={now} />
        </div>
      </div>
      <div className="home-grid__side">
        <DoneThisWeek now={now} />
        <ComingUp schedules={today.upcoming} now={now} />
        <PinnedMemories memories={memories} />
        <NextTodos />
      </div>
    </div>
  );
}

type StatsProps = { today: Today; memories: LoadState<MemoryItem[]>; now: Date };

function Stats({ today, memories, now }: StatsProps) {
  const next = today.upcoming[0];
  const nextTime = next?.next_run_at ? formatRelative(next.next_run_at, now) : null;
  const overdue = today.todos_due.filter((todo) => todo.overdue).length;
  const memoryCount = memories.status === 'ready' ? memories.data.length : null;
  return (
    <div className="stats">
      <Stat
        to="/schedules"
        icon={<CalendarClock size={18} strokeWidth={1.7} className="tint-quiet" />}
        title={nextTime ? `Next ${nextTime}` : 'Nothing scheduled'}
        note={nextTime ? next.title : 'Ask Grove for a reminder'}
      />
      <Stat
        to="/todos"
        icon={<CircleCheck size={18} strokeWidth={1.7} className="tint-green" />}
        title={plural(today.open_todo_count, 'open to-do')}
        note={overdue > 0 ? `${overdue} overdue` : `${today.todos_due.length} due today`}
      />
      <Stat
        to="/memories"
        icon={<Brain size={18} strokeWidth={1.7} className="tint-quiet" />}
        title={memoryCount === null ? 'Memories' : plural(memoryCount, 'memory', 'memories')}
        note="What Grove remembers"
      />
    </div>
  );
}

/** Finished to-dos in the last 7 days, with one small bar per day. */
function DoneThisWeek({ now }: { now: Date }) {
  const { closedTodos } = useAppData();
  const perDay = donePerDay(closedTodos.status === 'ready' ? closedTodos.data : [], now);
  const total = perDay.reduce((sum, count) => sum + count, 0);
  const most = Math.max(...perDay, 1);
  return (
    <Link to="/todos" className="card stat">
      <ChartNoAxesColumn size={18} strokeWidth={1.7} className="tint-quiet" aria-hidden="true" />
      <span className="stat__text">
        <strong>{closedTodos.status === 'ready' ? `${total} done` : 'To-dos done'}</strong>
        <span>Last 7 days</span>
      </span>
      <span className="week-bars" aria-hidden="true">
        {perDay.map((count, index) => (
          <i key={index} style={{ height: `${Math.max((count / most) * 100, 8)}%` }} />
        ))}
      </span>
    </Link>
  );
}

type ListNoteProps = { list: LoadState<unknown>; count: number; empty: string };

/** The state of a card's list: loading, failed or empty. Null when there are rows to show. */
function ListNote({ list, count, empty }: ListNoteProps) {
  if (list.status === 'loading') return <p className="tile__note">Loading…</p>;
  if (list.status === 'error') return <p className="tile__note">{list.message}</p>;
  return count === 0 ? <p className="tile__note">{empty}</p> : null;
}

/** Triggers and goals: the things Grove keeps an eye on. */
function ActiveWatches({ now }: { now: Date }) {
  const schedules = useLoad(getSchedules);
  const isWatch = (item: ScheduleItem) =>
    (item.kind === 'trigger' || item.kind === 'goal') &&
    (item.status === 'active' || item.status === 'paused');
  const watches = schedules.status === 'ready' ? schedules.data.filter(isWatch) : [];
  return (
    <Tile
      icon={<Eye {...HEAD_ICON} />}
      title="Active watches"
      link={{ to: '/schedules', label: 'View all' }}
    >
      <ListNote
        list={schedules}
        count={watches.length}
        empty="Say “when X happens, do Y” in the chat to add one."
      />
      {watches.slice(0, LIST_LIMIT).map((watch) => (
        <Link key={watch.id} to="/schedules" className="row row--link">
          <i className={watch.status === 'active' ? 'status-dot status-dot--on' : 'status-dot'} />
          <span className="row__text">
            <strong>{watch.title}</strong>
            <span>{watchNote(watch, now)}</span>
          </span>
        </Link>
      ))}
    </Tile>
  );
}

function watchNote(watch: ScheduleItem, now: Date): string {
  if (watch.status === 'paused') return 'Paused';
  const lastRun = watch.last_run?.finished_at;
  if (lastRun) return `Last run ${formatRelative(lastRun, now)}`;
  return capitalize(watch.when_text);
}

const FAILED_STATUSES = ['error', 'rejected'];

function RecentActivity({ now }: { now: Date }) {
  const activity = useLoad(loadLatestActivity);
  const items = activity.status === 'ready' ? activity.data : [];
  return (
    <Tile
      icon={<Zap {...HEAD_ICON} />}
      title="Recent activity"
      link={{ to: '/activity', label: 'View all' }}
    >
      <ListNote list={activity} count={items.length} empty="What Grove does will show up here." />
      {items.map((item) => (
        <ActivityRow key={item.id} item={item} now={now} />
      ))}
    </Tile>
  );
}

function ActivityRow({ item, now }: { item: ActivityItem; now: Date }) {
  let icon = <CircleCheck size={16} strokeWidth={1.7} className="tint-green" aria-hidden="true" />;
  let note = item.app;
  if (item.status === 'waiting') {
    icon = <Clock size={18} strokeWidth={1.7} aria-hidden="true" />;
    note = `${item.app} · needs your approval`;
  }
  if (FAILED_STATUSES.includes(item.status)) {
    icon = <CircleX size={18} strokeWidth={1.7} className="tint-red" aria-hidden="true" />;
    note = `${item.app} · ${item.status === 'error' ? 'failed' : 'rejected'}`;
  }
  return (
    <div className="row">
      {icon}
      <span className="row__text">
        <strong>{readableName(item.action)}</strong>
        <span>{note}</span>
      </span>
      <time className="row__end">{formatRelative(item.created_at, now)}</time>
    </div>
  );
}

function ComingUp({ schedules, now }: { schedules: ScheduleItem[]; now: Date }) {
  const planned = schedules.filter((schedule) => schedule.next_run_at !== null);
  return (
    <Tile
      icon={<CalendarClock {...HEAD_ICON} />}
      title="Coming up"
      link={{ to: '/schedules', label: 'View all' }}
    >
      {planned.length === 0 && <p className="tile__note">Nothing is scheduled.</p>}
      <ol className="timeline">
        {planned.slice(0, LIST_LIMIT).map((schedule) => (
          <li key={schedule.id}>
            <span>{formatWhen(schedule.next_run_at as string, now)}</span>
            {schedule.title}
          </li>
        ))}
      </ol>
    </Tile>
  );
}

function PinnedMemories({ memories }: { memories: LoadState<MemoryItem[]> }) {
  const pinned = memories.status === 'ready' ? memories.data.filter((item) => item.pinned) : [];
  return (
    <Tile
      icon={<Bookmark {...HEAD_ICON} />}
      title="Pinned memories"
      link={{ to: '/memories', label: 'View all' }}
    >
      <ListNote list={memories} count={pinned.length} empty="Pin a memory to keep it here." />
      <ul className="pins">
        {pinned.slice(0, PINNED_LIMIT).map((memory) => (
          <li key={memory.id}>{memory.content}</li>
        ))}
      </ul>
    </Tile>
  );
}

function NextTodos() {
  const todos = useLoad(loadOpenTodos);
  const open = todos.status === 'ready' ? todos.data : [];
  return (
    <Tile
      icon={<ListChecks {...HEAD_ICON} />}
      title="Next up"
      link={{ to: '/todos', label: 'View all' }}
    >
      <ListNote list={todos} count={open.length} empty="No open to-dos." />
      {open.slice(0, LIST_LIMIT).map((todo) => (
        <TodoRow key={todo.id} todo={todo} />
      ))}
    </Tile>
  );
}

/** A to-do with a checkbox. It stays ticked in place, so the list does not jump. */
function TodoRow({ todo }: { todo: Todo }) {
  const { refresh } = useAppData();
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function markDone() {
    setDone(true);
    setError(null);
    try {
      await completeTodo(todo.id);
      refresh();
    } catch (caught) {
      setDone(false);
      setError(errorMessage(caught));
    }
  }

  const due = todo.overdue ? 'Overdue' : capitalize(todo.due_label ?? '');
  return (
    <label className="tick">
      <input type="checkbox" checked={done} disabled={done} onChange={() => void markDone()} />
      <i aria-hidden="true">
        <Check size={13} strokeWidth={3} />
      </i>
      <span className="tick__title">{todo.title}</span>
      <span className={todo.overdue ? 'tick__due tint-red' : 'tick__due'}>{error ?? due}</span>
    </label>
  );
}
