import type { ReactNode } from 'react';
import type { ActionCard, StreamEvent } from '../../api/types';
import { AppIcon } from '../../components/AppIcon';
import { actionVerb } from './approvalText';
import { DECIDED_TEXT, useDecision, type Decision, type DecisionPhase } from './useDecision';
import './ApprovalCard.css';

type ApprovalCardProps = {
  approvalId: number;
  card: ActionCard;
  // False when "Always allow" would change nothing, so the button is hidden.
  canAlwaysAllow: boolean;
  // Extra details on the right of the top line, e.g. "2 min ago".
  meta?: ReactNode;
  // Receives the rest of Grove's reply, streamed after the decision.
  onEvent?: (event: StreamEvent) => void;
  // Called when the decision went through; completed is false if the reply stopped part way.
  onSettled?: (approved: boolean, completed: boolean) => void;
};

/** One action waiting for the owner, with Approve & …, Always allow and Reject. */
export function ApprovalCard(props: ApprovalCardProps) {
  const { approvalId, card, canAlwaysAllow, meta, onEvent, onSettled } = props;
  const { phase, error, decide } = useDecision({ approvalId, onEvent, onSettled });

  return (
    <section className="approval-card" aria-label="Waiting for your approval">
      <div className="approval-card__head">
        <AppIcon app={card.app} />
        <span className="approval-card__heading">
          <strong>{card.title}</strong>
          {card.app}
        </span>
        {meta && <span className="approval-card__meta">{meta}</span>}
      </div>
      <div className="approval-card__body">
        <ActionDetails card={card} />
      </div>
      <div className="approval-card__actions">
        <Actions
          phase={phase}
          verb={actionVerb(card.text ?? card.title)}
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

/** What the action will do: short details as rows, written text in full below them. */
export function ActionDetails({ card }: { card: ActionCard }) {
  if (card.text !== null) return <div className="action-details__text">{card.text}</div>;
  return (
    <dl className="action-details">
      {card.fields.map((field) => (
        <div
          key={`${field.label}: ${field.value}`}
          className={field.is_long ? 'action-details__long' : undefined}
        >
          <dt>{field.label}</dt>
          <dd className={field.is_long ? 'action-details__text' : undefined}>{field.value}</dd>
        </div>
      ))}
    </dl>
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
