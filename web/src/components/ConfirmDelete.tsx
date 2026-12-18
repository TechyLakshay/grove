import { useState } from 'react';
import type { ReactNode } from 'react';

type ConfirmDeleteProps = {
  // What is being deleted, for screen readers: "Delete Morning brief".
  label: string;
  onConfirm: () => Promise<void>;
  // The first button's look; a small text button by default.
  trigger?: ReactNode;
  triggerClassName?: string;
};

/** A delete button that asks "Are you sure?" before doing anything. */
export function ConfirmDelete({
  label,
  onConfirm,
  trigger = 'Delete',
  triggerClassName = 'btn-small',
}: ConfirmDeleteProps) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);

  async function confirm() {
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
      setAsking(false);
    }
  }

  if (!asking) {
    return (
      <button
        type="button"
        className={triggerClassName}
        aria-label={label}
        onClick={() => setAsking(true)}
      >
        {trigger}
      </button>
    );
  }
  return (
    <span className="confirm-delete" role="group" aria-label={`${label}: are you sure?`}>
      <span className="confirm-delete__question">Are you sure?</span>
      <button type="button" className="btn-small btn-danger" onClick={confirm} disabled={busy}>
        {busy ? 'Deleting…' : 'Yes, delete'}
      </button>
      <button type="button" className="btn-small" onClick={() => setAsking(false)} disabled={busy}>
        Cancel
      </button>
    </span>
  );
}
