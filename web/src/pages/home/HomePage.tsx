import { ArrowUp } from 'lucide-react';
import { useState, type FormEvent, type KeyboardEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import type { Today } from '../../api/types';
import { useAppData } from '../../app/appData';
import { TopBar } from '../../app/TopBar';
import { ErrorNote } from '../../components/ui';
import { formatLongDate, greeting, plural } from '../../lib/format';
import type { ChatLocationState } from '../chat/ChatPage';
import { HomeCards } from './HomeCards';
import './HomePage.css';

/** The dashboard: a greeting, today's cards, and a message box that stays in view. */
export function HomePage() {
  const { appearance, today } = useAppData();
  const now = today.status === 'ready' ? new Date(today.data.now) : new Date();
  return (
    <div className="home">
      <TopBar>
        <h1 className="home__greeting">{greeting(now)}</h1>
        <p className="home__summary">
          {formatLongDate(now)} ·{' '}
          {today.status === 'ready' ? daySummary(today.data) : 'Getting your day ready…'}
        </p>
      </TopBar>
      <div className="home__body">
        {today.status === 'error' && <ErrorNote message={today.message} onRetry={today.reload} />}
        {today.status === 'ready' && <HomeCards today={today.data} />}
      </div>
      <AskBox name={appearance.name} />
    </div>
  );
}

/** One plain sentence about what needs the owner today. */
function daySummary(today: Today): string {
  const waiting = today.pending_approvals.length;
  const due = today.todos_due.length;
  const parts: string[] = [];
  if (waiting > 0) parts.push(`${plural(waiting, 'approval')} waiting for you`);
  if (due > 0) parts.push(`${plural(due, 'to-do')} due`);
  if (parts.length === 0) return 'Nothing needs you right now.';
  return `You have ${parts.join(' and ')}.`;
}

function AskBox({ name }: { name: string }) {
  const navigate = useNavigate();
  const [text, setText] = useState('');

  function send(event?: FormEvent) {
    event?.preventDefault();
    const message = text.trim();
    if (message === '') return;
    const state: ChatLocationState = { draft: message };
    navigate('/chat', { state });
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter makes a new line, like most chat apps.
    if (event.key === 'Enter' && !event.shiftKey) send(event);
  }

  return (
    <div className="home__dock">
      <form className="pill-form ask-box" onSubmit={send}>
        <label htmlFor="ask" className="sr-only">
          Ask {name}
        </label>
        <textarea
          id="ask"
          rows={1}
          placeholder={`Ask ${name} anything`}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <button
          type="submit"
          className="send-button"
          aria-label="Send"
          disabled={text.trim() === ''}
        >
          <ArrowUp size={17} strokeWidth={2} aria-hidden="true" />
        </button>
      </form>
    </div>
  );
}
