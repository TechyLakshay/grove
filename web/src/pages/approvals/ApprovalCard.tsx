import { ShieldCheck } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { ApiError, decideApproval, errorMessage } from '../../api/client';
import type { StreamEvent } from '../../api/types';
import './ApprovalCard.css';

const ALREADY_DECIDED = 409;

// "always" approves this action and stops asking for this kind of action.
type Decision = 'approve' | 'always' | 'reject';

type Phase =
  | { name: 'open' }
  | { name: 'sending'; decision: Decision }
  | { name: 'decided'; decision: Decision }
  | { name: 'closed'; message: string };

const DECIDED_TEXT: Record<Decision, string> = {
  approve: 'Approved',
  always: "Approved · won't ask again for this (undo in Settings)",
  reject: 'Rejected · nothing was done',
};

type ApprovalCardProps = {
  approvalId: number;
  summary: string;
  // False when "Always allow" would change nothing, so the button is hidden.
  canAlwaysAllow: boolean;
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

/** One action waiting for the owner, with Approve & …, Always allow and Reject. */
export function ApprovalCard(props: ApprovalCardProps) {
  const { approvalId, summary, canAlwaysAllow, heading, meta, verb, onEvent, onSettled } = props;
  const [phase, setPhase] = useState<Phase>({ name: 'open' });
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: Decision) {
    const approved = decision !== 'reject';
    setPhase({ name: 'sending', decision });
    setError(null);
    try {
      const completed = await decideApproval(
        approvalId,
        approved,
        (event) => onEvent?.(event),
        undefined,
        decision === 'always',
      );
      setPhase({ name: 'decided', decision });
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
        <Actions phase={phase} verb={verb} canAlwaysAllow={canAlwaysAllow} onDecide={decide} />
        {error && (
          <p className="inline-error" role="alert">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}

type ActionsProps = {
  phase: Phase;
  verb: string;
  canAlwaysAllow: boolean;
  onDecide: (decision: Decision) => void;
};

function Actions({ phase, verb, canAlwaysAllow, onDecide }: ActionsProps) {
  if (phase.name === 'decided') {
    const rejected = phase.decision === 'reject';
    return (
      <p className={rejected ? 'approval-card__rejected' : 'inline-ok'} role="status">
        {DECIDED_TEXT[phase.decision]}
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
  const sendingNow = (decision: Decision) => sending && phase.decision === decision;
  return (
    <>
      <button
        type="button"
        className="btn-primary"
        disabled={sending}
        onClick={() => onDecide('approve')}
      >
        {sendingNow('approve') ? 'Approving…' : `Approve & ${verb}`}
      </button>
      {canAlwaysAllow && (
        <button
          type="button"
          className="btn-secondary"
          disabled={sending}
          title="Approve this, and do this kind of action without asking from now on"
          onClick={() => onDecide('always')}
        >
          {sendingNow('always') ? 'Approving…' : 'Always allow'}
        </button>
      )}
      <button
        type="button"
        className="btn-secondary"
        disabled={sending}
        onClick={() => onDecide('reject')}
      >
        {sendingNow('reject') ? 'Rejecting…' : 'Reject'}
      </button>
      <span className="approval-card__hint">Nothing happens until you approve.</span>
    </>
  );
}
