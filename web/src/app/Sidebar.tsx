import {
  Activity,
  Brain,
  ChartNoAxesColumn,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Clock,
  House,
  ListChecks,
  MessageCircle,
  Plug,
  Search,
  Settings,
  type LucideIcon,
} from 'lucide-react';
import { useCallback, useState } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { getConnectors } from '../api/client';
import { LeafLogo } from '../components/ui';
import { plural } from '../lib/format';
import { donePercent, donePerDay } from '../lib/progress';
import { useLoad } from '../lib/useLoad';
import { appsFrom } from '../pages/connectors/apps';
import { useAppData } from './appData';
import { SearchDialog } from './SearchDialog';
import { useOnlineStatus } from './TopBar';
import './Sidebar.css';

type MenuLink = { to: string; label: string; icon: LucideIcon };

const MENU: MenuLink[] = [
  { to: '/', label: 'Dashboard', icon: House },
  { to: '/approvals', label: 'Approvals', icon: CircleCheck },
  { to: '/memories', label: 'Memories', icon: Brain },
  { to: '/todos', label: 'To-dos', icon: ListChecks },
  { to: '/schedules', label: 'Schedules', icon: Clock },
  { to: '/activity', label: 'Activity', icon: Activity },
  { to: '/connectors', label: 'Connectors', icon: Plug },
  { to: '/chat', label: 'Chat and history', icon: MessageCircle },
];

/** The left navigation: logo and search, the assistant, the menu, and a small quick panel. */
export function Sidebar() {
  const [slim, setSlim] = useState(false);
  const [searching, setSearching] = useState(false);
  const closeSearch = useCallback(() => setSearching(false), []);
  const FoldIcon = slim ? ChevronRight : ChevronLeft;
  return (
    <nav aria-label="Main" className={slim ? 'sidebar sidebar--slim' : 'sidebar'}>
      <div className="sidebar__brand">
        <LeafLogo size={26} />
        <span className="sidebar__name">Grove</span>
        <button
          type="button"
          className="icon-button"
          aria-label="Search"
          title="Search"
          onClick={() => setSearching(true)}
        >
          <Search size={18} strokeWidth={1.8} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="icon-button sidebar__fold"
          aria-label={slim ? 'Expand sidebar' : 'Collapse sidebar'}
          onClick={() => setSlim(!slim)}
        >
          <FoldIcon size={15} strokeWidth={2} aria-hidden="true" />
        </button>
      </div>
      <AssistantRow />
      <Menu />
      <QuickPanel />
      <div className="sidebar__foot">
        <NavLink to="/settings" className="icon-button" aria-label="Settings" title="Settings">
          <Settings size={18} strokeWidth={1.8} aria-hidden="true" />
        </NavLink>
      </div>
      {searching && <SearchDialog pages={MENU} onClose={closeSearch} />}
    </nav>
  );
}

/** The assistant's name and whether its background jobs run. */
function AssistantRow() {
  const { appearance } = useAppData();
  const status = useOnlineStatus();
  return (
    <Link to="/settings" className="assistant-row" title={`${appearance.name}'s settings`}>
      <span className="assistant-row__initial" aria-hidden="true">
        {appearance.name.charAt(0).toUpperCase()}
        <i className={status.online ? 'status-dot status-dot--on' : 'status-dot'} />
      </span>
      <span className="assistant-row__text">
        <strong>{appearance.name}</strong>
        <span>Personal space</span>
      </span>
      <ChevronRight size={16} strokeWidth={1.8} aria-hidden="true" />
    </Link>
  );
}

function Menu() {
  const { today } = useAppData();
  const { pathname } = useLocation();
  const counts: Record<string, number> = {};
  if (today.status === 'ready') {
    counts['/approvals'] = today.data.pending_approvals.length;
    counts['/todos'] = today.data.open_todo_count;
  }
  const isHere = (to: string) => (to === '/' ? pathname === '/' : pathname.startsWith(to));
  const position = MENU.findIndex((link) => isHere(link.to));
  return (
    <div className="menu">
      <i
        className="menu__glide"
        aria-hidden="true"
        style={{
          transform: `translateY(calc(${Math.max(position, 0)} * var(--menu-step)))`,
          opacity: position < 0 ? 0 : 1,
        }}
      />
      {MENU.map(({ to, label, icon: Icon }) => (
        <NavLink key={to} to={to} end={to === '/'} className="menu__link" title={label}>
          <Icon size={17} strokeWidth={1.7} aria-hidden="true" />
          <span className="menu__label">{label}</span>
          {counts[to] > 0 && <span className="menu__count">{counts[to]}</span>}
        </NavLink>
      ))}
    </div>
  );
}

type PanelTab = 'progress' | 'connectors';

const PANEL_TABS: { id: PanelTab; label: string; icon: LucideIcon }[] = [
  { id: 'progress', label: 'Progress', icon: ChartNoAxesColumn },
  { id: 'connectors', label: 'Connectors', icon: Plug },
];

/** A small panel at the bottom: finished to-dos, or which apps are connected. */
function QuickPanel() {
  const [tab, setTab] = useState<PanelTab>('progress');
  return (
    <section className="quick-panel" aria-label="Quick panel">
      <div className="quick-panel__tabs">
        {PANEL_TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            aria-label={`Show ${label.toLowerCase()}`}
            aria-pressed={tab === id}
            title={label}
            onClick={() => setTab(id)}
          >
            <Icon size={15} strokeWidth={1.8} aria-hidden="true" />
          </button>
        ))}
      </div>
      {tab === 'progress' ? <ProgressTab /> : <ConnectorsTab />}
    </section>
  );
}

function ProgressTab() {
  const { today, closedTodos } = useAppData();
  if (today.status !== 'ready' || closedTodos.status !== 'ready') {
    return <p className="quick-panel__body quick-panel__note">Your progress will show here.</p>;
  }
  const done = donePerDay(closedTodos.data, new Date(today.data.now)).reduce((a, b) => a + b, 0);
  const open = today.data.open_todo_count;
  const percent = donePercent(done, open);
  return (
    <Link to="/todos" className="quick-panel__body">
      <span className="ring">
        <svg viewBox="0 0 64 64" aria-hidden="true">
          <circle cx="32" cy="32" r="27" />
          {percent > 0 && (
            <circle
              className="ring__arc"
              cx="32"
              cy="32"
              r="27"
              pathLength="100"
              strokeDasharray={`${percent} 100`}
            />
          )}
        </svg>
        {percent}%
      </span>
      <span>
        <strong>{plural(done, 'to-do')} done</strong>
        <span className="quick-panel__note">in the last 7 days</span>
        <span className="quick-panel__note">{open} still open</span>
      </span>
    </Link>
  );
}

function ConnectorsTab() {
  const connectors = useLoad(getConnectors);
  if (connectors.status !== 'ready') {
    const text = connectors.status === 'error' ? connectors.message : 'Loading…';
    return <p className="quick-panel__body quick-panel__note">{text}</p>;
  }
  const apps = appsFrom(connectors.data);
  const connected = apps.filter((app) => app.state === 'connected');
  const names = connected.map((connector) => connector.name).join(', ');
  return (
    <Link to="/connectors" className="quick-panel__body">
      <span className="quick-panel__icon">
        <Plug size={20} strokeWidth={1.7} aria-hidden="true" />
      </span>
      <span>
        <strong>
          {connected.length} of {apps.length} connected
        </strong>
        <span className="quick-panel__note quick-panel__names">{names || 'Set one up'}</span>
      </span>
    </Link>
  );
}
