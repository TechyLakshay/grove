import { useState } from 'react';
import { Link } from 'react-router-dom';
import { deleteSchedule, errorMessage, getSchedules, getWebhookAddress } from '../../api/client';
import type { ScheduleItem } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { ConfirmDelete } from '../../components/ConfirmDelete';
import { Chip, EmptyState, ErrorNote, Skeleton, type ChipTone } from '../../components/ui';
import { capitalize, formatWhen, plural } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';
import './SchedulesPage.css';

const KIND_CHIPS: Record<ScheduleItem['kind'], { tone: ChipTone; label: string }> = {
  brief: { tone: 'violet', label: 'Grove job' },
  wrapup: { tone: 'violet', label: 'Grove job' },
  reminder: { tone: 'plain', label: 'Reminder' },
  action: { tone: 'warn', label: 'Action' },
  goal: { tone: 'ok', label: 'Goal' },
  trigger: { tone: 'violet', label: 'Trigger' },
};

const STATUS_CHIPS: Record<ScheduleItem['status'], { tone: ChipTone; label: string }> = {
  active: { tone: 'ok', label: 'Active' },
  paused: { tone: 'warn', label: 'Paused' },
  finished: { tone: 'plain', label: 'Finished' },
  cancelled: { tone: 'plain', label: 'Cancelled' },
};

/** Reminders, timed actions and Grove's own jobs, with a delete button for each. */
export function SchedulesPage() {
  const schedules = useLoad(getSchedules);
  const [error, setError] = useState<string | null>(null);

  async function remove(schedule: ScheduleItem) {
    setError(null);
    try {
      await deleteSchedule(schedule.id);
      schedules.update((list) => list.filter((item) => item.id !== schedule.id));
    } catch (caught) {
      setError(`Couldn't delete "${schedule.title}". ${errorMessage(caught)}`);
    }
  }

  return (
    <PageFrame title="Schedules">
      <div className="page-intro">
        <div>
          <h1 className="page-title">Schedules</h1>
          <p className="page-lead">
            Reminders, things Grove does on a timer or when something happens, and its own daily
            jobs. Ask in chat to add one.
          </p>
        </div>
        <Link to="/chat" className="btn-primary page-intro__aside">
          New schedule
        </Link>
      </div>
      {schedules.status === 'loading' && <Skeleton rows={4} label="Loading schedules" />}
      {schedules.status === 'error' && (
        <ErrorNote message={schedules.message} onRetry={schedules.reload} />
      )}
      {error && <ErrorNote message={error} />}
      {schedules.status === 'ready' && (
        <>
          <ScheduleStats schedules={schedules.data} />
          <ScheduleTable schedules={schedules.data} onDelete={remove} />
        </>
      )}
    </PageFrame>
  );
}

function ScheduleStats({ schedules }: { schedules: ScheduleItem[] }) {
  const active = schedules.filter((schedule) => schedule.status === 'active');
  const next = active
    .filter((schedule) => schedule.next_run_at !== null)
    .sort((a, b) => (a.next_run_at ?? '').localeCompare(b.next_run_at ?? ''))[0];
  const ended = schedules.length - active.length;
  return (
    <div className="schedule-stats">
      <div className="schedule-stat card">
        <span className="schedule-stat__label">Next up</span>
        <span className="schedule-stat__value">{next ? next.title : 'Nothing planned'}</span>
        {next?.next_run_at && (
          <span className="schedule-stat__note schedule-stat__note--ok">
            {formatWhen(next.next_run_at)}
          </span>
        )}
      </div>
      <div className="schedule-stat card">
        <span className="schedule-stat__label">Active</span>
        <span className="schedule-stat__value">{plural(active.length, 'schedule')}</span>
        <span className="schedule-stat__note">
          {ended > 0 ? `${ended} not running` : 'All running'}
        </span>
      </div>
    </div>
  );
}

type ScheduleTableProps = {
  schedules: ScheduleItem[];
  onDelete: (schedule: ScheduleItem) => Promise<void>;
};

function ScheduleTable({ schedules, onDelete }: ScheduleTableProps) {
  if (schedules.length === 0) {
    return (
      <EmptyState>
        No schedules yet. Ask Grove to remind you of something, or to check something every day.
      </EmptyState>
    );
  }
  return (
    <div className="table-scroll">
      <table className="t" style={{ minWidth: 900 }}>
        <thead>
          <tr>
            <th scope="col" style={{ width: '24%' }}>
              Name
            </th>
            <th scope="col" style={{ width: '10%' }}>
              Type
            </th>
            <th scope="col" style={{ width: '16%' }}>
              Repeats
            </th>
            <th scope="col" style={{ width: '14%' }}>
              Next run
            </th>
            <th scope="col" style={{ width: '14%' }}>
              Last run
            </th>
            <th scope="col" style={{ width: '9%' }}>
              Status
            </th>
            <th scope="col" style={{ width: '13%' }}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {schedules.map((schedule) => (
            <ScheduleRow key={schedule.id} schedule={schedule} onDelete={onDelete} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ScheduleRow({
  schedule,
  onDelete,
}: {
  schedule: ScheduleItem;
  onDelete: (schedule: ScheduleItem) => Promise<void>;
}) {
  const kind = KIND_CHIPS[schedule.kind] ?? { tone: 'plain', label: schedule.kind };
  const status = STATUS_CHIPS[schedule.status] ?? { tone: 'plain', label: schedule.status };
  return (
    <tr>
      <th scope="row" className="schedule-name">
        {schedule.title}
        {schedule.is_webhook && <CopyAddress scheduleId={schedule.id} />}
      </th>
      <td>
        <Chip tone={kind.tone}>{kind.label}</Chip>
      </td>
      <td className="schedule-when">{capitalize(schedule.when_text)}</td>
      <td>
        {schedule.status === 'active' && schedule.next_run_at
          ? formatWhen(schedule.next_run_at)
          : '—'}
      </td>
      <td className="cell-muted">{lastRunText(schedule)}</td>
      <td>
        <Chip tone={status.tone}>{status.label}</Chip>
      </td>
      <td>
        <ConfirmDelete label={`Delete ${schedule.title}`} onConfirm={() => onDelete(schedule)} />
      </td>
    </tr>
  );
}

const COPY_LABELS = { idle: 'Copy address', copied: 'Copied', failed: "Couldn't copy, try again" };

/** Copies a webhook's secret address; fetched only on click, so it is never just lying around. */
function CopyAddress({ scheduleId }: { scheduleId: number }) {
  const [state, setState] = useState<keyof typeof COPY_LABELS>('idle');

  async function copy() {
    try {
      const { path } = await getWebhookAddress(scheduleId);
      await navigator.clipboard.writeText(`${window.location.origin}${path}`);
      setState('copied');
    } catch {
      setState('failed');
    }
  }

  return (
    <button type="button" className="copy-address" onClick={() => void copy()}>
      {COPY_LABELS[state]}
    </button>
  );
}

/** "Today, 08:00 · ok", or a dash when it never ran. */
function lastRunText(schedule: ScheduleItem): string {
  const last = schedule.last_run;
  if (last === null) return '—';
  if (last.finished_at === null) return capitalize(last.status);
  return `${formatWhen(last.finished_at)} · ${last.status}`;
}
