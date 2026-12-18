// Small shared pieces: chips, loading skeletons, empty and error notes, the orb.
import type { ReactNode } from 'react';

export type ChipTone = 'ok' | 'warn' | 'bad' | 'violet' | 'plain';

/** A small coloured label. */
export function Chip({ tone, children }: { tone: ChipTone; children: ReactNode }) {
  return <span className={`chip chip--${tone}`}>{children}</span>;
}

/** Grey shimmering rows shown while data loads. */
export function Skeleton({ rows = 3, label = 'Loading' }: { rows?: number; label?: string }) {
  return (
    <div className="skeleton" role="status" aria-label={label}>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="skeleton__line" />
      ))}
    </div>
  );
}

/** A calm note when a list has nothing in it. */
export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="empty-state">{children}</p>;
}

/** A friendly error with an optional "Try again" button. */
export function ErrorNote({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="error-note" role="alert">
      <span>{message}</span>
      {onRetry && (
        <button type="button" className="btn-small" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

/** Grove's round gradient logo. */
export function Orb({ size, glow = false }: { size: number; glow?: boolean }) {
  const shadow = glow ? `0 ${size / 6}px ${size / 2}px var(--orb-shadow)` : undefined;
  return (
    <span
      className="orb"
      aria-hidden="true"
      style={{ width: size, height: size, boxShadow: shadow }}
    />
  );
}
