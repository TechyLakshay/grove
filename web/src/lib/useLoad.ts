import { useCallback, useEffect, useState } from 'react';
import { errorMessage } from '../api/client';

export type LoadState<T> =
  { status: 'loading' } | { status: 'ready'; data: T } | { status: 'error'; message: string };

export type Loaded<T> = LoadState<T> & {
  reload: () => void;
  // Changes the loaded data in place, e.g. after a to-do is marked done.
  update: (change: (data: T) => T) => void;
};

/**
 * Loads data when the component appears (and again when `load` or `refreshKey` changes).
 * `load` must be stable: define it outside the component or wrap it in useCallback.
 */
export function useLoad<T>(
  load: (signal: AbortSignal) => Promise<T>,
  refreshKey: unknown = null,
): Loaded<T> {
  const [state, setState] = useState<LoadState<T>>({ status: 'loading' });
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (data) => setState({ status: 'ready', data }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setState({ status: 'error', message: errorMessage(error) });
      },
    );
    return () => controller.abort();
  }, [load, refreshKey, version]);

  const reload = useCallback(() => setVersion((value) => value + 1), []);
  const update = useCallback(
    (change: (data: T) => T) =>
      setState((current) =>
        current.status === 'ready' ? { status: 'ready', data: change(current.data) } : current,
      ),
    [],
  );
  return { ...state, reload, update };
}
