import { House, Menu, MessageCircle, Plus, Shield, SquareCheck, X, Zap } from 'lucide-react';
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { Mascot } from '../components/Mascot';
import { AppDataProvider, useAppData } from './appData';
import { BellButton } from './BellButton';
import { Sidebar } from './Sidebar';
import './AppShell.css';

/**
 * The signed-in layout. On wide screens: the navigation on the left, the page on the right.
 * On phones: a slim top bar, the navigation as a slide-out menu, and tabs at the bottom.
 */
export function AppShell() {
  const { pathname } = useLocation();
  // The menu is open for the page it was opened on, so moving to another page closes it.
  const [menuOpenOn, setMenuOpenOn] = useState<string | null>(null);
  const menuOpen = menuOpenOn === pathname;
  const closeMenu = useCallback(() => setMenuOpenOn(null), []);
  useCloseOnEscape(menuOpen, closeMenu);
  return (
    <AppDataProvider>
      <div className={menuOpen ? 'shell shell--menu-open' : 'shell'}>
        <MobileTopBar menuOpen={menuOpen} onOpenMenu={() => setMenuOpenOn(pathname)} />
        <div className="shell__nav" id="main-menu">
          <button
            type="button"
            className="shell__close icon-button"
            aria-label="Close menu"
            onClick={closeMenu}
          >
            <X size={18} strokeWidth={2} aria-hidden="true" />
          </button>
          <Sidebar />
        </div>
        {menuOpen && (
          <button
            type="button"
            className="shell__backdrop"
            aria-label="Close menu"
            tabIndex={-1}
            onClick={closeMenu}
          />
        )}
        <main className="shell__main">
          <Outlet />
        </main>
        <MobileTabs />
      </div>
    </AppDataProvider>
  );
}

/** Closes the phone menu when Escape is pressed. */
function useCloseOnEscape(open: boolean, close: () => void) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, close]);
}

type MobileTopBarProps = { menuOpen: boolean; onOpenMenu: () => void };

/** Phones only: the menu button, the assistant's face and name, and New chat. */
function MobileTopBar({ menuOpen, onOpenMenu }: MobileTopBarProps) {
  const { appearance } = useAppData();
  return (
    <header className="mobile-bar">
      <button
        type="button"
        className="icon-button"
        aria-label="Open menu"
        aria-controls="main-menu"
        aria-expanded={menuOpen}
        onClick={onOpenMenu}
      >
        <Menu size={20} strokeWidth={1.9} aria-hidden="true" />
      </button>
      <Link to="/" className="mobile-bar__brand">
        <Mascot kind={appearance.kind} color={appearance.color} size={26} />
        <span>{appearance.name}</span>
      </Link>
      <BellButton className="icon-button" />
      <Link to="/chat" className="icon-button" aria-label="New chat">
        <Plus size={20} strokeWidth={2} aria-hidden="true" />
      </Link>
    </header>
  );
}

const TABS = [
  { to: '/', label: 'Home', icon: House, end: true },
  { to: '/chat', label: 'Chat', icon: MessageCircle, end: false },
  { to: '/approvals', label: 'Approvals', icon: Shield, end: false },
  { to: '/todos', label: 'To-dos', icon: SquareCheck, end: false },
  { to: '/activity', label: 'Activity', icon: Zap, end: false },
];

/** Phones only: the five most used pages as tabs at the bottom of the screen. */
function MobileTabs() {
  const { today } = useAppData();
  const waiting = today.status === 'ready' ? today.data.pending_approvals.length : 0;
  return (
    <nav className="mobile-tabs" aria-label="Quick">
      {TABS.map(({ to, label, icon: Icon, end }) => (
        <NavLink key={to} to={to} end={end} className="mobile-tabs__tab">
          <span className="mobile-tabs__icon">
            <Icon size={20} strokeWidth={1.9} aria-hidden="true" />
            {to === '/approvals' && waiting > 0 && (
              <span className="mobile-tabs__badge" aria-label={`${waiting} waiting`}>
                {waiting}
              </span>
            )}
          </span>
          {label}
        </NavLink>
      ))}
    </nav>
  );
}

type PageFrameProps = { title: string; children: ReactNode };

/** A normal page: the "Grove / Page" bar and a centred column. */
export function PageFrame({ title, children }: PageFrameProps) {
  return (
    <>
      <header className="page-header">
        <div className="breadcrumb">
          Grove <span aria-hidden="true">/</span> <strong>{title}</strong>
        </div>
      </header>
      <div className="page-body">{children}</div>
    </>
  );
}
