import { useState } from 'react';
import { errorMessage, getActivity } from '../../api/client';
import type { ActivityItem } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { Chip, EmptyState, ErrorNote, Skeleton, type ChipTone } from '../../components/ui';
import { capitalize, formatWhen } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';
import './ActivityPage.css';

const PAGE_SIZE = 50;
const ALL_APPS = 'All';

const loadFirstPage = (signal: AbortSignal) => getActivity(PAGE_SIZE, null, signal);

const STATUS_CHIPS: Record<string, { tone: ChipTone; label: string }> = {
  ok: { tone: 'ok', label: 'Done' },
  error: { tone: 'bad', label: 'Failed' },
  rejected: { tone: 'bad', label: 'Rejected' },
  waiting: { tone: 'warn', label: 'Waiting for you' },
};

const ACCESS_LABELS: Record<ActivityItem['access'], string> = {
  read: 'Read',
  internal: 'Inside Grove',
  write: 'Change',
};

/** The audit log in plain words: what Grove read or did, newest first. */
export function ActivityPage() {
  const activity = useLoad(loadFirstPage);
  const [app, setApp] = useState(ALL_APPS);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  // Set once a page comes back shorter than asked for: there is nothing older.
  const [reachedEnd, setReachedEnd] = useState(false);

  const items = activity.status === 'ready' ? activity.data : [];
  const hasMore = !reachedEnd && items.length > 0 && items.length % PAGE_SIZE === 0;
  const apps = [ALL_APPS, ...new Set(items.map((item) => item.app))];
  const shown = app === ALL_APPS ? items : items.filter((item) => item.app === app);

  async function loadMore() {
    const lastId = items.at(-1)?.id ?? null;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const older = await getActivity(PAGE_SIZE, lastId);
      activity.update((current) => [...current, ...older]);
      if (older.length < PAGE_SIZE) setReachedEnd(true);
    } catch (caught) {
      setMoreError(errorMessage(caught));
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <PageFrame title="Activity">
      <div>
        <h1 className="page-title">Activity</h1>
        <p className="page-lead">
          Everything Grove read, did or was asked to do. Nothing is hidden.
        </p>
      </div>
      {activity.status === 'ready' && items.length > 0 && (
        <AppFilters apps={apps} current={app} onSelect={setApp} />
      )}
      {activity.status === 'loading' && <Skeleton rows={5} label="Loading activity" />}
      {activity.status === 'error' && (
        <ErrorNote message={activity.message} onRetry={activity.reload} />
      )}
      {activity.status === 'ready' && <ActivityTable items={shown} />}
      {moreError && <ErrorNote message={moreError} />}
      {hasMore && (
        <button
          type="button"
          className="btn-secondary activity-more"
          onClick={loadMore}
          disabled={loadingMore}
        >
          {loadingMore ? 'Loading…' : 'Load more'}
        </button>
      )}
      <p className="activity-footnote">
        Kept on your machine. Email and page text is never stored here, only what Grove did.
      </p>
    </PageFrame>
  );
}

type AppFiltersProps = { apps: string[]; current: string; onSelect: (app: string) => void };

function AppFilters({ apps, current, onSelect }: AppFiltersProps) {
  return (
    <div className="activity-filters" role="group" aria-label="Filter by app">
      {apps.map((name) => (
        <button
          key={name}
          type="button"
          aria-pressed={name === current}
          className="filter-chip"
          onClick={() => onSelect(name)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

function ActivityTable({ items }: { items: ActivityItem[] }) {
  if (items.length === 0)
    return <EmptyState>Nothing yet. What Grove reads and does shows up here.</EmptyState>;
  return (
    <div className="table-scroll">
      <table className="t" style={{ minWidth: 780 }}>
        <thead>
          <tr>
            <th scope="col" style={{ width: '17%' }}>
              When
            </th>
            <th scope="col" style={{ width: '15%' }}>
              App
            </th>
            <th scope="col" style={{ width: '38%' }}>
              What happened
            </th>
            <th scope="col" style={{ width: '14%' }}>
              Kind
            </th>
            <th scope="col" style={{ width: '16%' }}>
              Status
            </th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const status = STATUS_CHIPS[item.status] ?? {
              tone: 'plain',
              label: capitalize(item.status),
            };
            return (
              <tr key={item.id}>
                <td className="cell-muted cell-nowrap">{formatWhen(item.created_at)}</td>
                <td>{item.app}</td>
                <td>{capitalize(item.action)}</td>
                <td className="activity-access">{ACCESS_LABELS[item.access] ?? item.access}</td>
                <td>
                  <Chip tone={status.tone}>{status.label}</Chip>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
