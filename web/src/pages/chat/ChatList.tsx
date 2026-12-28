import { Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Link, NavLink, useNavigate, useParams } from 'react-router-dom';
import { deleteAllConversations, deleteConversation } from '../../api/client';
import type { Conversation } from '../../api/types';
import { useAppData } from '../../app/appData';
import { formatWhen, localDayKey } from '../../lib/format';

const CHANNEL_NAMES: Record<string, string> = { telegram: 'Telegram', web: 'Web', api: 'API' };

/** A conversation's channel as people say it: "Telegram". */
function channelName(channel: string): string {
  return CHANNEL_NAMES[channel] ?? channel;
}

// Which delete is waiting for "Are you sure?": one chat (its id), every chat, or none.
type PendingDelete = number | 'all' | null;

/** The column with every chat, today's first, and bins to delete one or all. */
export function ChatList({ onPick }: { onPick: () => void }) {
  const { conversations, refresh } = useAppData();
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const [pending, setPending] = useState<PendingDelete>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const chats = conversations.status === 'ready' ? conversations.data : [];

  async function confirmDelete() {
    if (pending === null) return;
    setBusy(true);
    setError(null);
    try {
      if (pending === 'all') await deleteAllConversations();
      else await deleteConversation(pending);
      // Leave a chat page whose chat no longer exists.
      const openChatIsGone = pending === 'all' || conversationId === String(pending);
      if (conversationId !== undefined && openChatIsGone) navigate('/chat');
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
        onClick={() => void confirmDelete()}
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
    <aside className="chat-list" aria-label="Your chats">
      <div className="chat-list__head">
        <h2>Chats</h2>
        {chats.length > 0 && (
          <button
            type="button"
            className="icon-button chat-bin"
            aria-label="Delete all chats"
            title="Delete all chats"
            onClick={() => setPending('all')}
          >
            <Trash2 size={16} strokeWidth={1.8} aria-hidden="true" />
          </button>
        )}
        <Link
          to="/chat"
          className="icon-button"
          aria-label="New chat"
          title="New chat"
          onClick={onPick}
        >
          <Plus size={18} strokeWidth={1.8} aria-hidden="true" />
        </Link>
      </div>
      {pending === 'all' && confirmBar('Delete all chats?')}
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      {conversations.status === 'error' && <p className="inline-error">{conversations.message}</p>}
      {groupByDay(chats).map((group) => (
        <div key={group.name}>
          <p className="chat-list__group">{group.name}</p>
          {group.chats.map((chat) =>
            pending === chat.id ? (
              <div key={chat.id}>{confirmBar('Delete this chat?')}</div>
            ) : (
              <ChatRow
                key={chat.id}
                chat={chat}
                onPick={onPick}
                onDelete={() => setPending(chat.id)}
              />
            ),
          )}
        </div>
      ))}
    </aside>
  );
}

/** Splits the chats into "Today" and "Earlier"; empty groups are left out. */
function groupByDay(chats: Conversation[]) {
  const today = localDayKey(new Date());
  const isToday = (chat: Conversation) => localDayKey(new Date(chat.updated_at)) === today;
  return [
    { name: 'Today', chats: chats.filter(isToday) },
    { name: 'Earlier', chats: chats.filter((chat) => !isToday(chat)) },
  ].filter((group) => group.chats.length > 0);
}

type ChatRowProps = { chat: Conversation; onPick: () => void; onDelete: () => void };

function ChatRow({ chat, onPick, onDelete }: ChatRowProps) {
  // Web chats are the usual case; only say where a chat came from when it was elsewhere.
  const source = chat.channel === 'web' ? '' : ` · ${channelName(chat.channel)}`;
  return (
    <div className="chat-row">
      <NavLink to={`/chat/${chat.id}`} className="chat-row__link" onClick={onPick}>
        <strong>{chat.title}</strong>
        <span>
          {formatWhen(chat.updated_at)}
          {source}
        </span>
      </NavLink>
      <button
        type="button"
        className="icon-button chat-bin"
        aria-label={`Delete chat: ${chat.title}`}
        title="Delete chat"
        onClick={onDelete}
      >
        <Trash2 size={15} strokeWidth={1.8} aria-hidden="true" />
      </button>
    </div>
  );
}
