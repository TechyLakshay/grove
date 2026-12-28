import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';

const THEMES = ['light', 'dark'] as const;
export type Theme = (typeof THEMES)[number];

// The colour themes offered in Settings. The colours themselves live in styles/theme.css.
// eslint-disable-next-line react-refresh/only-export-components
export const COLOR_THEMES = [
  'copper',
  'graphite',
  'blue',
  'teal',
  'green',
  'amber',
  'rose',
  'violet',
] as const;
export type ColorTheme = (typeof COLOR_THEMES)[number];

// These two choices are all Grove keeps in localStorage. Nothing personal goes there.
const THEME_KEY = 'grove-theme';
const COLOR_KEY = 'grove-color';

type ThemeContextValue = {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggle: () => void;
  color: ColorTheme;
  setColor: (color: ColorTheme) => void;
};

const ThemeContext = createContext<ThemeContextValue | null>(null);

/** The saved choice, or the fallback when nothing valid is saved. */
function readChoice<T extends string>(key: string, choices: readonly T[], fallback: T): T {
  try {
    const saved = window.localStorage.getItem(key);
    return choices.find((choice) => choice === saved) ?? fallback;
  } catch {
    // Storage can be blocked (private mode); use the default.
    return fallback;
  }
}

/** Remembers a choice in this browser. */
function saveChoice(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Not saved; the choice still applies for this visit.
  }
}

/** Holds the light/dark and colour choices and puts them on <html>, where the CSS reads them. */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => readChoice(THEME_KEY, THEMES, 'dark'));
  const [color, setColorState] = useState<ColorTheme>(() =>
    readChoice(COLOR_KEY, COLOR_THEMES, 'copper'),
  );

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('g-dark', theme === 'dark');
    root.classList.toggle('g-light', theme === 'light');
    root.dataset.color = color;
  }, [theme, color]);

  const setTheme = useCallback((next: Theme) => {
    setThemeState(next);
    saveChoice(THEME_KEY, next);
  }, []);

  const setColor = useCallback((next: ColorTheme) => {
    setColorState(next);
    saveChoice(COLOR_KEY, next);
  }, []);

  const toggle = useCallback(
    () => setTheme(theme === 'dark' ? 'light' : 'dark'),
    [theme, setTheme],
  );
  const value = useMemo(
    () => ({ theme, setTheme, toggle, color, setColor }),
    [theme, setTheme, toggle, color, setColor],
  );
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

/** The current theme and ways to change it. */
// eslint-disable-next-line react-refresh/only-export-components
export function useTheme(): ThemeContextValue {
  const value = useContext(ThemeContext);
  if (value === null) throw new Error('useTheme must be used inside ThemeProvider.');
  return value;
}
