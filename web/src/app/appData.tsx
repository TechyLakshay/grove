import { createContext, useCallback, useContext, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { getAppearance, getConversations, getToday } from '../api/client';
import type { Appearance, Conversation, Today } from '../api/types';
import { useLoad, type Loaded } from '../lib/useLoad';

/** Shown until the server's appearance arrives, so the shell never jumps. */
const DEFAULT_APPEARANCE: Appearance = { name: 'Grove', kind: 'sprout', color: '#4CCB98' };

type AppData = {
  appearance: Appearance;
  setAppearance: (appearance: Appearance) => void;
  today: Loaded<Today>;
  conversations: Loaded<Conversation[]>;
  // Fetches today's summary and the chat list again, after something changed them.
  refresh: () => void;
};

const AppDataContext = createContext<AppData | null>(null);

/** Loads what the sidebar, Home and Chat share: appearance, today's summary and chats. */
export function AppDataProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const [bump, setBump] = useState(0);
  // Moving to another page refreshes the counts in the sidebar.
  const refreshKey = `${pathname}#${bump}`;
  const loadedAppearance = useLoad(getAppearance);
  // The appearance saved in Customize wins over the one loaded at start.
  const [savedAppearance, setAppearance] = useState<Appearance | null>(null);
  const today = useLoad(getToday, refreshKey);
  const conversations = useLoad(getConversations, refreshKey);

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
      refresh,
    }),
    [appearance, setAppearance, today, conversations, refresh],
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
