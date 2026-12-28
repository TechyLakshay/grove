import { CircleCheck } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import type { ActionCard, ApprovalItem, StreamEvent } from '../../api/types';
import { useAppData } from '../../app/appData';
import { AppIcon } from '../../components/AppIcon';
import { Markdown } from '../../components/Markdown';
import { ActionDetails } from '../approvals/ApprovalCard';
import { cardNote } from '../approvals/approvalText';
import { DECIDED_TEXT, useDecision } from '../approvals/useDecision';
import { Tile } from './Tile';

/** Everything waiting for the owner, decided right on Home. */
export function PendingApprovals({ waiting }: { waiting: ApprovalItem[] }) {
  // Decided rows stay on screen, so the owner can read what Grove answered.
  const [decided, setDecided] = useState<ApprovalItem[]>([]);
  const decidedIds = decided.map((approval) => approval.id);
  const stillWaiting = waiting.filter((approval) => !decidedIds.includes(approval.id));
  const rows = [...stillWaiting, ...decided].sort((a, b) => b.id - a.id);
  return (
    <Tile
      icon={<CircleCheck size={16} strokeWidth={1.7} aria-hidden="true" />}
      title="Pending approvals"
      count={stillWaiting.length}
      link={{ to: '/approvals', label: 'View all' }}
    >
      {rows.length === 0 && (
        <div className="caught-up">
          <CircleCheck size={24} strokeWidth={1.6} className="tint-green" aria-hidden="true" />
          <strong>All caught up</strong>
          <span>Grove asks here before it sends, books or changes anything.</span>
        </div>
      )}
      {rows.map((approval) => (
        <ApprovalRow
          key={approval.id}
          approval={approval}
          onDecided={() => setDecided((current) => [...current, approval])}
        />
      ))}
    </Tile>
  );
}

const SHORT_LINE = 60;

/** Whether the row already shows everything the owner would approve. */
function fitsInRow(card: ActionCard): boolean {
  const note = cardNote(card);
  if (note.length > SHORT_LINE) return false;
  if (card.text !== null) return card.text === note;
  return card.fields.length <= 2 && card.fields.every((field) => !field.is_long);
}

type ApprovalRowProps = { approval: ApprovalItem; onDecided: () => void };

function ApprovalRow({ approval, onDecided }: ApprovalRowProps) {
  const { refresh } = useAppData();
  const [open, setOpen] = useState(false);
  const [reply, setReply] = useState('');
  const { phase, error, decide } = useDecision({
    approvalId: approval.id,
    onEvent: (event: StreamEvent) => {
      if (event.event === 'token') setReply((text) => text + event.data);
    },
    onSettled: () => {
      onDecided();
      refresh();
    },
  });
  const sending = phase.name === 'sending';
  const finished = phase.name === 'decided' || phase.name === 'closed';

  function approve() {
    // Safety: nothing is approved unseen. A longer action opens first; the next click approves.
    if (!fitsInRow(approval.card) && !open) setOpen(true);
    else void decide('approve');
  }

  return (
    <div className="approval-row">
      <AppIcon app={approval.app} />
      <button
        type="button"
        className="approval-row__text"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <strong>{approval.card.title}</strong>
        <span>{cardNote(approval.card) || approval.app}</span>
      </button>
      {finished ? (
        <span className="approval-row__result" role="status">
          {phase.name === 'decided' ? DECIDED_TEXT[phase.decision] : phase.message}
        </span>
      ) : (
        <span className="approval-row__actions">
          <button
            type="button"
            className="btn-small btn-primary"
            disabled={sending}
            onClick={approve}
          >
            {sending && phase.decision === 'approve' ? 'Approving…' : 'Approve'}
          </button>
          <button type="button" className="btn-small" onClick={() => setOpen(!open)}>
            {open ? 'Hide' : 'Details'}
          </button>
          <button
            type="button"
            className="btn-small"
            disabled={sending}
            onClick={() => void decide('reject')}
          >
            {sending && phase.decision === 'reject' ? 'Dismissing…' : 'Dismiss'}
          </button>
        </span>
      )}
      {open && (
        <div className="approval-row__wide">
          <ActionDetails card={approval.card} />
        </div>
      )}
      {error && (
        <p className="inline-error approval-row__wide" role="alert">
          {error}
        </p>
      )}
      {reply !== '' && (
        <div className="approval-row__wide approval-row__reply">
          <Markdown text={reply} />
          <Link to={`/chat/${approval.conversation_id}`}>Open the chat</Link>
        </div>
      )}
    </div>
  );
}
