import { useState } from 'react';
import { ApiError, decideApproval, errorMessage } from '../../api/client';
import type { StreamEvent } from '../../api/types';

const ALREADY_DECIDED = 409;

// "always" approves this action and stops asking for this kind of action.
export type Decision = 'approve' | 'always' | 'reject';

export type DecisionPhase =
  | { name: 'open' }
  | { name: 'sending'; decision: Decision }
  | { name: 'decided'; decision: Decision }
  | { name: 'closed'; message: string };

export const DECIDED_TEXT: Record<Decision, string> = {
  approve: 'Approved',
  always: "Approved · won't ask again for this (undo in Settings)",
  reject: 'Rejected · nothing was done',
};

type DecisionOptions = {
  approvalId: number;
  // Receives the rest of Grove's reply, streamed after the decision.
  onEvent?: (event: StreamEvent) => void;
  // Called when the decision went through; completed is false if the reply stopped part way.
  onSettled?: (approved: boolean, completed: boolean) => void;
};

/** Sends the owner's decision on one action and remembers how far it got. */
export function useDecision({ approvalId, onEvent, onSettled }: DecisionOptions) {
  const [phase, setPhase] = useState<DecisionPhase>({ name: 'open' });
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

  return { phase, error, decide };
}
