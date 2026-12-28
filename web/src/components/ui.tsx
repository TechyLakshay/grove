// Small shared pieces: chips, loading skeletons, empty and error notes, the logo.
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

const LEAF_PATH =
  'M21 2.5C9.5 2.8 3 7 3 14.2c0 2 .6 3.6 1.5 4.9C6.5 13.5 10.5 10 16 8 11 11.5 7.7 15.3 6 21.5c8.5.8 15-4.5 15-19z';

/** Grove's leaf in a small square; it sways while Grove is busy. */
export function LeafLogo({ size, busy = false }: { size: number; busy?: boolean }) {
  return (
    <span
      className={busy ? 'leaf-logo leaf-logo--busy' : 'leaf-logo'}
      aria-hidden="true"
      style={{ width: size, height: size, borderRadius: size / 4 }}
    >
      <svg width={size * 0.54} height={size * 0.54} viewBox="0 0 24 24">
        <path d={LEAF_PATH} fill="currentColor" />
      </svg>
    </span>
  );
}
