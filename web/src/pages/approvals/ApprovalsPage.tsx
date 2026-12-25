import { useState } from 'react';
import { Link } from 'react-router-dom';
import { getApprovals } from '../../api/client';
import type { ApprovalItem, StreamEvent } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { useAppData } from '../../app/appData';
import { Markdown } from '../../components/Markdown';
import { Chip, EmptyState, ErrorNote, Skeleton, type ChipTone } from '../../components/ui';
import { formatRelative, formatWhen, readableName } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';
import { ApprovalCard } from './ApprovalCard';
import { actionVerb } from './approvalText';

const loadPending = (signal: AbortSignal) => getApprovals('pending', signal);
const loadDecided = (signal: AbortSignal) => getApprovals('decided', signal);

const DECISION_CHIPS: Record<string, { tone: ChipTone; label: string }> = {
  approved: { tone: 'ok', label: 'Approved' },
  rejected: { tone: 'bad', label: 'Rejected' },
  expired: { tone: 'plain', label: 'Expired' },
};

/** The approvals inbox: actions waiting for the owner, and past decisions. */
export function ApprovalsPage() {
  const pending = useLoad(loadPending);
  const decided = useLoad(loadDecided);
  const { refresh } = useAppData();
  const reloadDecided = decided.reload;

  function settled() {
    refresh();
    reloadDecided();
  }

  return (
    <PageFrame title="Approvals">
      <div>
        <h1 className="page-title">Approvals</h1>
        <p className="page-lead">
          Grove asks here before it sends, books, edits or deletes anything. You see exactly what
          will happen.
        </p>
      </div>
      <h2 className="section-label">
        Waiting for you{pending.status === 'ready' ? ` · ${pending.data.length}` : ''}
      </h2>
      {pending.status === 'loading' && <Skeleton rows={2} label="Loading approvals" />}
      {pending.status === 'error' && (
        <ErrorNote message={pending.message} onRetry={pending.reload} />
      )}
      {pending.status === 'ready' && pending.data.length === 0 && (
        <EmptyState>
          Nothing is waiting for you. Grove will ask here before it changes anything.
        </EmptyState>
      )}
      {pending.status === 'ready' &&
        pending.data.map((approval) => (
          <PendingApproval key={approval.id} approval={approval} onSettled={settled} />
        ))}
      <h2 className="section-label">Past decisions</h2>
      {decided.status === 'loading' && <Skeleton rows={3} label="Loading past decisions" />}
      {decided.status === 'error' && (
        <ErrorNote message={decided.message} onRetry={decided.reload} />
      )}
      {decided.status === 'ready' && <DecisionTable approvals={decided.data} />}
    </PageFrame>
  );
}

/** A waiting card; after a decision it shows the rest of Grove's reply below it. */
function PendingApproval({
  approval,
  onSettled,
}: {
  approval: ApprovalItem;
  onSettled: () => void;
}) {
  const [reply, setReply] = useState('');
  const [stoppedEarly, setStoppedEarly] = useState(false);

  function onEvent(event: StreamEvent) {
    if (event.event === 'token') setReply((text) => text + event.data);
  }

  return (
    <div className="approval-entry">
      <ApprovalCard
        approvalId={approval.id}
        summary={approval.summary}
        canAlwaysAllow={approval.can_always_allow}
        heading={
          <>
            <Chip tone="warn">{approval.app}</Chip>
            <span>{readableName(approval.tool_name)}</span>
          </>
        }
        meta={formatRelative(approval.created_at)}
        verb={actionVerb(`${approval.tool_name} ${approval.summary}`)}
        onEvent={onEvent}
        onSettled={(_approved, completed) => {
          setStoppedEarly(!completed);
          onSettled();
        }}
      />
      {reply !== '' && (
        <div className="approval-entry__reply">
          <Markdown text={reply} />
          <Link to={`/chat/${approval.conversation_id}`}>Open the chat</Link>
        </div>
      )}
      {stoppedEarly && <p className="inline-error">The reply stopped part way. Try again.</p>}
    </div>
  );
}

function DecisionTable({ approvals }: { approvals: ApprovalItem[] }) {
  if (approvals.length === 0) return <EmptyState>No decisions yet.</EmptyState>;
  return (
    <div className="table-scroll">
      <table className="t" style={{ minWidth: 640 }}>
        <thead>
          <tr>
            <th scope="col" style={{ width: '20%' }}>
              When
            </th>
            <th scope="col" style={{ width: '18%' }}>
              App
            </th>
            <th scope="col" style={{ width: '46%' }}>
              Action
            </th>
            <th scope="col" style={{ width: '16%' }}>
              Decision
            </th>
          </tr>
        </thead>
        <tbody>
          {approvals.map((approval) => {
            const chip = DECISION_CHIPS[approval.status] ?? {
              tone: 'plain',
              label: approval.status,
            };
            return (
              <tr key={approval.id}>
                <td className="cell-muted">
                  {formatWhen(approval.decided_at ?? approval.created_at)}
                </td>
                <td>{approval.app}</td>
                <td className="approval-entry__summary">{approval.summary}</td>
                <td>
                  <Chip tone={chip.tone}>{chip.label}</Chip>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
