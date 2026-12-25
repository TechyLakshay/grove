import {
  Book,
  Clock,
  House,
  MessageCircle,
  Moon,
  Plug,
  Plus,
  Settings,
  Shield,
  SquareCheck,
  Sun,
  Trash2,
  Zap,
  type LucideIcon,
} from 'lucide-react';
import { useState } from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { deleteAllConversations, deleteConversation } from '../api/client';
import type { Conversation } from '../api/types';
import { Mascot } from '../components/Mascot';
import { Orb } from '../components/ui';
import { formatWhen } from '../lib/format';
import { useAppData } from './appData';
import { BellButton } from './BellButton';
import { useTheme } from './theme';
import './Sidebar.css';

const RECENT_CHAT_LIMIT = 8;
const ICON_SIZE = 19;
const PANEL_ICON_SIZE = 16;

type RailLink = { to: string; label: string; icon: LucideIcon; end?: boolean };

const RAIL_LINKS: RailLink[] = [
  { to: '/', label: 'Home', icon: House, end: true },
  { to: '/chat', label: 'Chat', icon: MessageCircle },
  { to: '/approvals', label: 'Approvals', icon: Shield },
  { to: '/schedules', label: 'Schedules', icon: Clock },
  { to: '/activity', label: 'Activity', icon: Zap },
  { to: '/connectors', label: 'Connectors', icon: Plug },
];

const CHANNEL_NAMES: Record<string, string> = { telegram: 'Telegram', web: 'Web', api: 'API' };

/** A conversation's channel as people say it: "Telegram". */
function channelName(channel: string): string {
  return CHANNEL_NAMES[channel] ?? channel;
}

/** The left navigation: a 64px icon rail and a 232px panel with chats and lists. */
export function Sidebar() {
  return (
    <nav aria-label="Main" className="sidebar">
      <IconRail />
      <SidePanel />
    </nav>
  );
}

function IconRail() {
  const { theme, toggle } = useTheme();
  const { today } = useAppData();
  const waiting = today.status === 'ready' ? today.data.pending_approvals.length : 0;
  return (
    <div className="rail">
      <Orb size={34} glow />
      <div className="rail__spacer" />
      <BellButton className="rail__link" />
      {RAIL_LINKS.map(({ to, label, icon: Icon, end }) => {
        const isApprovals = to === '/approvals';
        const fullLabel = isApprovals && waiting > 0 ? `${label}, ${waiting} waiting` : label;
        return (
          <NavLink
            key={to}
            to={to}
            end={end}
            aria-label={fullLabel}
            title={label}
            className="rail__link"
          >
            <Icon size={ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
            {isApprovals && waiting > 0 && <span className="rail__badge" />}
          </NavLink>
        );
      })}
      <div className="rail__bottom">
        <button
          type="button"
          className="rail__link"
          onClick={toggle}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? (
            <Sun size={ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
          ) : (
            <Moon size={ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
          )}
        </button>
        <NavLink to="/settings" aria-label="Settings" title="Settings" className="rail__link">
          <Settings size={ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
        </NavLink>
        <div role="img" aria-label="You" className="rail__avatar">
          Y
        </div>
      </div>
    </div>
  );
}

function SidePanel() {
  const { today } = useAppData();
  const openTodos = today.status === 'ready' ? today.data.open_todo_count : null;
  const waiting = today.status === 'ready' ? today.data.pending_approvals.length : 0;
  return (
    <div className="panel">
      <div className="panel__brand">Grove</div>
      <Link to="/chat" className="panel__new-chat">
        <Plus size={PANEL_ICON_SIZE} strokeWidth={2} aria-hidden="true" />
        New chat
      </Link>
      <AgentCard />
      <RecentChats />
      <div className="panel__lists">
        <NavLink to="/todos" className="panel__link">
          <SquareCheck size={PANEL_ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
          To-dos
          {openTodos !== null && <span className="panel__count">{openTodos}</span>}
        </NavLink>
        <NavLink to="/memories" className="panel__link">
          <Book size={PANEL_ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
          Memories
        </NavLink>
        <NavLink to="/approvals" className="panel__link">
          <Shield size={PANEL_ICON_SIZE} strokeWidth={1.9} aria-hidden="true" />
          Approvals
          {waiting > 0 && (
            <span className="panel__badge" aria-label={`${waiting} waiting`}>
              {waiting}
            </span>
          )}
        </NavLink>
      </div>
    </div>
  );
}

function AgentCard() {
  const { appearance } = useAppData();
  return (
    <div className="panel__group">
      <div className="panel__heading">AGENTS</div>
      <Link to="/customize" title={`Customize your ${appearance.name}`} className="agent-card">
        <span className="agent-card__face">
          <Mascot kind={appearance.kind} color={appearance.color} size={28} />
        </span>
        <span className="agent-card__text">
          <span className="agent-card__name">{appearance.name}</span>
          <span className="agent-card__role">Your personal assistant</span>
        </span>
        <span className="agent-card__online" aria-hidden="true" />
      </Link>
      <div className="agent-card agent-card--soon">
        <span className="agent-card__placeholder" aria-hidden="true" />
        Specialists · soon
      </div>
    </div>
  );
}

// Which delete is waiting for "Are you sure?": one chat (its id), every chat, or none.
type PendingDelete = number | 'all' | null;

function RecentChats() {
  const { conversations, refresh } = useAppData();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [pending, setPending] = useState<PendingDelete>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (conversations.status !== 'ready' || conversations.data.length === 0) return null;
  const recent = conversations.data.slice(0, RECENT_CHAT_LIMIT);

  async function confirmDelete() {
    if (pending === null) return;
    setBusy(true);
    setError(null);
    try {
      if (pending === 'all') await deleteAllConversations();
      else await deleteConversation(pending);
      // Leave a chat page whose chat no longer exists.
      const openChat = pathname.startsWith('/chat/');
      if (openChat && (pending === 'all' || pathname === `/chat/${pending}`)) navigate('/chat');
      setPending(null);
      refresh();
    } catch {
      setError("Couldn't delete. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const confirmBar = (question: string) => (
    <div className="chat-confirm" role="group" aria-label={question}>
      <span className="chat-confirm__question">{question}</span>
      <button
        type="button"
        className="btn-small btn-danger"
        onClick={confirmDelete}
        disabled={busy}
      >
        {busy ? 'Deleting…' : 'Delete'}
      </button>
      <button type="button" className="btn-small" onClick={() => setPending(null)} disabled={busy}>
        Cancel
      </button>
    </div>
  );

  return (
    <div className="panel__group panel__group--chats">
      <div className="panel__heading panel__heading--row">
        RECENT CHATS
        <button
          type="button"
          className="chat-bin chat-bin--all"
          aria-label="Delete all chats"
          title="Delete all chats"
          onClick={() => setPending('all')}
        >
          <Trash2 size={14} strokeWidth={1.9} aria-hidden="true" />
        </button>
      </div>
      {pending === 'all' && confirmBar('Delete all chats?')}
      {error && <div className="chat-confirm__error">{error}</div>}
      {recent.map((conversation) =>
        pending === conversation.id ? (
          <div key={conversation.id}>{confirmBar('Delete this chat?')}</div>
        ) : (
          <RecentChat
            key={conversation.id}
            conversation={conversation}
            onDelete={() => setPending(conversation.id)}
          />
        ),
      )}
    </div>
  );
}

function RecentChat({
  conversation,
  onDelete,
}: {
  conversation: Conversation;
  onDelete: () => void;
}) {
  // Web chats are the usual case; only say where a chat came from when it was elsewhere.
  const source = conversation.channel === 'web' ? '' : ` · ${channelName(conversation.channel)}`;
  return (
    <div className="recent-chat-row">
      <NavLink to={`/chat/${conversation.id}`} className="recent-chat">
        <span className="recent-chat__title">{conversation.title}</span>
        <span className="recent-chat__meta">
          {formatWhen(conversation.updated_at)}
          {source}
        </span>
      </NavLink>
      <button
        type="button"
        className="chat-bin"
        aria-label={`Delete chat: ${conversation.title}`}
        title="Delete chat"
        onClick={onDelete}
      >
        <Trash2 size={14} strokeWidth={1.9} aria-hidden="true" />
      </button>
    </div>
  );
}
