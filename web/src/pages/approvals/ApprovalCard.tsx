import { ShieldCheck } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { ApiError, decideApproval, errorMessage } from '../../api/client';
import type { StreamEvent } from '../../api/types';
import './ApprovalCard.css';

const ALREADY_DECIDED = 409;

type Phase =
  | { name: 'open' }
  | { name: 'sending'; approved: boolean }
  | { name: 'decided'; approved: boolean }
  | { name: 'closed'; message: string };

type ApprovalCardProps = {
  approvalId: number;
  summary: string;
  // The top line: what kind of action this is.
  heading: ReactNode;
  // Extra details on the right of the top line, e.g. "2 min ago".
  meta?: ReactNode;
  verb: string;
  // Receives the rest of Grove's reply, streamed after the decision.
  onEvent?: (event: StreamEvent) => void;
  // Called when the decision went through; completed is false if the reply stopped part way.
  onSettled?: (approved: boolean, completed: boolean) => void;
};

/** One action waiting for the owner, with Approve & … and Reject. */
export function ApprovalCard(props: ApprovalCardProps) {
  const { approvalId, summary, heading, meta, verb, onEvent, onSettled } = props;
  const [phase, setPhase] = useState<Phase>({ name: 'open' });
  const [error, setError] = useState<string | null>(null);

  async function decide(approved: boolean) {
    setPhase({ name: 'sending', approved });
    setError(null);
    try {
      const completed = await decideApproval(approvalId, approved, (event) => onEvent?.(event));
      setPhase({ name: 'decided', approved });
      onSettled?.(approved, completed);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === ALREADY_DECIDED) {
        setPhase({ name: 'closed', message: caught.message });
        return;
      }
      setPhase({ name: 'open' });
      setError(errorMessage(caught));
    }
  }

  return (
    <section className="approval-card" aria-label="Waiting for your approval">
      <div className="approval-card__head">
        <ShieldCheck size={16} strokeWidth={2} aria-hidden="true" />
        <span className="approval-card__heading">{heading}</span>
        {meta && <span className="approval-card__meta">{meta}</span>}
      </div>
      <div className="approval-card__body">
        <div className="approval-card__summary">{summary}</div>
      </div>
      <div className="approval-card__actions">
        <Actions phase={phase} verb={verb} onDecide={decide} />
        {error && (
          <p className="inline-error" role="alert">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}

type ActionsProps = { phase: Phase; verb: string; onDecide: (approved: boolean) => void };

function Actions({ phase, verb, onDecide }: ActionsProps) {
  if (phase.name === 'decided') {
    return (
      <p className={phase.approved ? 'inline-ok' : 'approval-card__rejected'} role="status">
        {phase.approved ? 'Approved' : 'Rejected · nothing was done'}
      </p>
    );
  }
  if (phase.name === 'closed') {
    return (
      <p className="approval-card__rejected" role="status">
        {phase.message}
      </p>
    );
  }
  const sending = phase.name === 'sending';
  return (
    <>
      <button
        type="button"
        className="btn-primary"
        disabled={sending}
        onClick={() => onDecide(true)}
      >
        {sending && phase.approved ? 'Approving…' : `Approve & ${verb}`}
      </button>
      <button
        type="button"
        className="btn-secondary"
        disabled={sending}
        onClick={() => onDecide(false)}
      >
        {sending && !phase.approved ? 'Rejecting…' : 'Reject'}
      </button>
      <span className="approval-card__hint">Nothing happens until you approve.</span>
    </>
  );
}
