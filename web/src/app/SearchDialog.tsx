import { MessageCircle, Search, Sparkles, type LucideIcon } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import type { ChatLocationState } from '../pages/chat/ChatPage';
import { useAppData } from './appData';

const CHAT_LIMIT = 6;

type SearchDialogProps = {
  pages: { to: string; label: string; icon: LucideIcon }[];
  onClose: () => void;
};

/** Finds pages and chats by name; Enter asks Grove the typed text. */
export function SearchDialog({ pages, onClose }: SearchDialogProps) {
  const { appearance, conversations } = useAppData();
  const navigate = useNavigate();
  const [text, setText] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    // showModal keeps the keyboard inside the dialog and closes it on Escape.
    dialog.current?.showModal?.();
  }, []);

  const wanted = text.trim().toLowerCase();
  const matches = (name: string) => name.toLowerCase().includes(wanted);
  const foundPages = pages.filter((page) => matches(page.label));
  const chats = conversations.status === 'ready' ? conversations.data : [];
  const foundChats = chats.filter((chat) => matches(chat.title)).slice(0, CHAT_LIMIT);

  function ask(event: FormEvent) {
    event.preventDefault();
    if (wanted === '') return;
    const state: ChatLocationState = { draft: text.trim() };
    navigate('/chat', { state });
    onClose();
  }

  return (
    <dialog
      ref={dialog}
      className="search"
      aria-label="Search"
      onClose={onClose}
      onClick={(event) => {
        // A click on the dialog itself, not on its content, is a click outside the box.
        if (event.target === dialog.current) onClose();
      }}
    >
      <form className="search__box" onSubmit={ask}>
        <label className="search__field">
          <Search size={18} strokeWidth={1.8} aria-hidden="true" />
          <span className="sr-only">Search pages and chats</span>
          <input
            autoFocus
            autoComplete="off"
            placeholder="Search pages and chats"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </label>
        <div className="search__results">
          {foundPages.map(({ to, label, icon: Icon }) => (
            <Link key={to} to={to} className="search__result" onClick={onClose}>
              <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
              {label}
            </Link>
          ))}
          {foundChats.map((chat) => (
            <Link
              key={chat.id}
              to={`/chat/${chat.id}`}
              className="search__result"
              onClick={onClose}
            >
              <MessageCircle size={17} strokeWidth={1.8} aria-hidden="true" />
              <span>{chat.title}</span>
            </Link>
          ))}
          {wanted !== '' && (
            <button type="submit" className="search__result search__result--ask">
              <Sparkles size={17} strokeWidth={1.8} aria-hidden="true" />
              <span>
                Ask {appearance.name}: {text.trim()}
              </span>
            </button>
          )}
        </div>
      </form>
    </dialog>
  );
}
