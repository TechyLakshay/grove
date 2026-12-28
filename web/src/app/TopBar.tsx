import { Moon, Sun } from 'lucide-react';
import type { ReactNode } from 'react';
import { useAppData } from './appData';
import { BellButton } from './BellButton';
import { useTheme } from './theme';

type OnlineStatus = { online: boolean; label: string; hint: string };

/** Whether Grove answers and its background jobs run, in words. */
// eslint-disable-next-line react-refresh/only-export-components
export function useOnlineStatus(): OnlineStatus {
  const { bell } = useAppData();
  if (bell.status === 'loading') return { online: false, label: 'Connecting', hint: '' };
  if (bell.status === 'error') return { online: false, label: 'Offline', hint: bell.message };
  if (!bell.data.worker_running) {
    return { online: false, label: 'Jobs off', hint: 'The background worker is not running.' };
  }
  return { online: true, label: 'Online', hint: 'Chat and background jobs are running.' };
}

/** The bar above every page: the page's own content, then status, bell and theme. */
export function TopBar({ children }: { children?: ReactNode }) {
  const status = useOnlineStatus();
  const { theme, toggle } = useTheme();
  const ThemeIcon = theme === 'dark' ? Sun : Moon;
  return (
    <header className="top-bar">
      <div className="top-bar__content">{children}</div>
      <div className="top-bar__tools">
        <span className="online-pill" title={status.hint}>
          <i className={status.online ? 'status-dot status-dot--on' : 'status-dot'} />
          {status.label}
        </span>
        <BellButton className="icon-button" />
        <button
          type="button"
          className="icon-button"
          onClick={toggle}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          <ThemeIcon size={18} strokeWidth={1.8} aria-hidden="true" />
        </button>
      </div>
    </header>
  );
}
