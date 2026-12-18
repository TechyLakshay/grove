import { ArrowUp } from 'lucide-react';
import { useState, type FormEvent, type KeyboardEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import type { Today } from '../../api/types';
import { useAppData } from '../../app/appData';
import { Mascot } from '../../components/Mascot';
import { ErrorNote } from '../../components/ui';
import { formatClock, formatLongDate, formatRelative, greeting, plural } from '../../lib/format';
import type { ChatLocationState } from '../chat/ChatPage';
import { SUGGESTIONS } from '../chat/chatItems';
import './HomePage.css';

/** The start page: a big "ask Grove" box and today's three cards. */
export function HomePage() {
  const { appearance, today } = useAppData();
  const now = today.status === 'ready' ? new Date(today.data.now) : new Date();
  return (
    <div className="home">
      <div
        className="home__glow"
        aria-hidden="true"
        style={{ background: glowFor(appearance.color) }}
      />
      <header className="home__header">
        <div className="breadcrumb">
          Grove <span aria-hidden="true">/</span> <strong>Home</strong>
        </div>
      </header>
      <div className="home__body">
        <Mascot kind={appearance.kind} color={appearance.color} size={72} label={appearance.name} />
        <div className="home__title">
          <p>
            {greeting(now)} · {formatLongDate(now)}
          </p>
          <h1>What should we get done today?</h1>
        </div>
        <AskBox name={appearance.name} />
        <p className="home__promise">
          {appearance.name} reads freely and asks before it sends, books or changes anything.
        </p>
        {today.status === 'error' && <ErrorNote message={today.message} onRetry={today.reload} />}
        <TodayCards today={today.status === 'ready' ? today.data : null} />
        <Suggestions />
      </div>
    </div>
  );
}

/** A soft glow behind the page in the owner's chosen colour. */
function glowFor(color: string): string {
  return `radial-gradient(closest-side, ${color} 0%, rgba(0,0,0,0) 100%)`;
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
    <form className="ask-box" onSubmit={send}>
      <label htmlFor="ask" className="sr-only">
        Ask {name}
      </label>
      <textarea
        id="ask"
        rows={3}
        placeholder={`Ask anything, or tell ${name} what to do…`}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="ask-box__bar">
        <span className="ask-box__hint">Enter to send · Shift+Enter for a new line</span>
        <button
          type="submit"
          className="send-button"
          aria-label="Send"
          disabled={text.trim() === ''}
        >
          <ArrowUp size={18} strokeWidth={2.2} aria-hidden="true" />
        </button>
      </div>
    </form>
  );
}

function TodayCards({ today }: { today: Today | null }) {
  if (today === null) {
    return (
      <div className="home-cards" aria-hidden="true">
        <div className="home-card home-card--loading" />
        <div className="home-card home-card--loading" />
        <div className="home-card home-card--loading" />
      </div>
    );
  }
  return (
    <div className="home-cards">
      <UpNextCard today={today} />
      <WaitingCard today={today} />
      <DueTodayCard today={today} />
    </div>
  );
}

function UpNextCard({ today }: { today: Today }) {
  const next = today.upcoming[0];
  if (next === undefined || next.next_run_at === null) {
    return (
      <Link to="/schedules" className="home-card">
        <span className="home-card__label home-card__label--ok">Up next</span>
        <span className="home-card__title">Nothing scheduled</span>
        <span className="home-card__note">Ask Grove to remind you of something.</span>
      </Link>
    );
  }
  return (
    <Link to="/schedules" className="home-card">
      <span className="home-card__label home-card__label--ok">
        Up next · {formatClock(next.next_run_at)}
      </span>
      <span className="home-card__title">{next.title}</span>
      <span className="home-card__note">
        Starts {formatRelative(next.next_run_at, new Date(today.now))}
      </span>
    </Link>
  );
}

function WaitingCard({ today }: { today: Today }) {
  const waiting = today.pending_approvals;
  const apps = [...new Set(waiting.map((approval) => approval.app))].join(' · ');
  return (
    <Link
      to="/approvals"
      className={waiting.length > 0 ? 'home-card home-card--warn' : 'home-card'}
    >
      <span className="home-card__label home-card__label--warn">Waiting for you</span>
      <span className="home-card__title">{plural(waiting.length, 'approval')}</span>
      <span className="home-card__note">
        {waiting.length > 0 ? apps : 'Nothing needs your OK.'}
      </span>
    </Link>
  );
}

function DueTodayCard({ today }: { today: Today }) {
  const due = today.todos_due;
  const late = due.filter((todo) => todo.overdue).length;
  let note =
    due.length > 0 ? 'All on time' : `${plural(today.open_todo_count, 'open to-do')} in total`;
  if (late > 0) note = `${late} ${late === 1 ? 'is' : 'are'} late`;
  return (
    <Link to="/todos" className="home-card">
      <span className="home-card__label home-card__label--violet">Due today</span>
      <span className="home-card__title">{plural(due.length, 'to-do')}</span>
      <span className="home-card__note">{note}</span>
    </Link>
  );
}

function Suggestions() {
  return (
    <div className="suggestions">
      <h2>Try asking</h2>
      <div className="suggestions__list">
        {SUGGESTIONS.map((suggestion) => {
          const state: ChatLocationState = { draft: suggestion };
          return (
            <Link key={suggestion} to="/chat" state={state} className="suggestion">
              {suggestion}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
