import { ShieldCheck } from 'lucide-react';
import type { ReactNode } from 'react';
import type { StreamEvent } from '../../api/types';
import { DECIDED_TEXT, useDecision, type Decision, type DecisionPhase } from './useDecision';
import './ApprovalCard.css';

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
  const { phase, error, decide } = useDecision({ approvalId, onEvent, onSettled });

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
        <Actions
          phase={phase}
          verb={verb}
          canAlwaysAllow={canAlwaysAllow}
          onDecide={(decision) => void decide(decision)}
        />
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
  phase: DecisionPhase;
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
