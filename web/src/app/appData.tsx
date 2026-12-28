import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { getAppearance, getBell, getConversations, getToday, getTodos } from '../api/client';
import type { Appearance, Bell, Conversation, Today, Todo } from '../api/types';
import { useLoad, type Loaded } from '../lib/useLoad';

/** Shown until the server's appearance arrives, so the shell never jumps. */
const DEFAULT_APPEARANCE: Appearance = { name: 'Grove', kind: 'sprout', color: '#4CCB98' };

type AppData = {
  appearance: Appearance;
  setAppearance: (appearance: Appearance) => void;
  today: Loaded<Today>;
  conversations: Loaded<Conversation[]>;
  // The latest finished and dropped to-dos, for the progress numbers.
  closedTodos: Loaded<Todo[]>;
  // What Grove told the owner unasked; asked for again every few seconds.
  bell: Loaded<Bell>;
  // Changes whenever something new is behind the bell.
  newestBellId: number;
  // Fetches today's summary and the chat list again, after something changed them.
  refresh: () => void;
};

const AppDataContext = createContext<AppData | null>(null);

const loadClosedTodos = (signal: AbortSignal) => getTodos('closed', signal);

const BELL_INTERVAL_MS = 15_000;

/** Calls `action` every few seconds, but only while the owner can see the page. */
function useRepeatWhileVisible(action: () => void) {
  useEffect(() => {
    const run = () => {
      if (document.visibilityState === 'visible') action();
    };
    const timer = window.setInterval(run, BELL_INTERVAL_MS);
    // Coming back to the tab shows what happened meanwhile right away.
    document.addEventListener('visibilitychange', run);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', run);
    };
  }, [action]);
}

/** Loads what the sidebar, Home and Chat share: appearance, today's summary and chats. */
export function AppDataProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const [bump, setBump] = useState(0);
  const bell = useLoad(getBell);
  useRepeatWhileVisible(bell.reload);
  const newestBellId = bell.status === 'ready' ? (bell.data.items[0]?.id ?? 0) : 0;
  const unread = bell.status === 'ready' ? bell.data.unread : 0;
  useEffect(() => {
    document.title = unread > 0 ? `(${unread}) Grove` : 'Grove';
  }, [unread]);
  // Moving to another page, or news from Grove, refreshes the counts in the sidebar.
  const refreshKey = `${pathname}#${bump}#${newestBellId}`;
  const loadedAppearance = useLoad(getAppearance);
  // The appearance saved in Customize wins over the one loaded at start.
  const [savedAppearance, setAppearance] = useState<Appearance | null>(null);
  const today = useLoad(getToday, refreshKey);
  const conversations = useLoad(getConversations, refreshKey);
  const closedTodos = useLoad(loadClosedTodos, refreshKey);

  const refresh = useCallback(() => setBump((value) => value + 1), []);
  let appearance = DEFAULT_APPEARANCE;
  if (loadedAppearance.status === 'ready') appearance = loadedAppearance.data;
  if (savedAppearance !== null) appearance = savedAppearance;

  const value = useMemo<AppData>(
    () => ({
      appearance,
      setAppearance,
      today,
      conversations,
      closedTodos,
      bell,
      newestBellId,
      refresh,
    }),
    [appearance, setAppearance, today, conversations, closedTodos, bell, newestBellId, refresh],
  );
  return <AppDataContext.Provider value={value}>{children}</AppDataContext.Provider>;
}

/** The shared data loaded by AppDataProvider. */
// eslint-disable-next-line react-refresh/only-export-components
export function useAppData(): AppData {
  const value = useContext(AppDataContext);
  if (value === null) throw new Error('useAppData must be used inside AppDataProvider.');
  return value;
}
