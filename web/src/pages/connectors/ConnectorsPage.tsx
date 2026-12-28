import { Lock } from 'lucide-react';
import { useState } from 'react';
import { getConnectors } from '../../api/client';
import type { Connector } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { AppIcon } from '../../components/AppIcon';
import { EmptyState, ErrorNote, Skeleton } from '../../components/ui';
import { useLoad } from '../../lib/useLoad';
import { appsFrom, type ConnectedApp } from './apps';
import './ConnectorsPage.css';

// Apps planned next; they have no connector yet.
const COMING_SOON = [{ name: 'Google Sheets', about: 'Log expenses, read your trackers' }];

const SECTIONS: { state: Connector['state']; title: string }[] = [
  { state: 'connected', title: 'Connected' },
  { state: 'failed', title: 'Needs attention' },
  { state: 'disabled', title: 'Available' },
];

/** The apps Grove can use, what each may read freely, and what needs approval. */
export function ConnectorsPage() {
  const connectors = useLoad(getConnectors);
  const [search, setSearch] = useState('');
  const needle = search.trim().toLowerCase();
  const matches = (text: string) => needle === '' || text.toLowerCase().includes(needle);
  const soon = COMING_SOON.filter((app) => matches(`${app.name} ${app.about}`));

  return (
    <PageFrame>
      <div className="page-intro">
        <div>
          <h1 className="page-title">Connectors</h1>
          <p className="page-lead">
            The apps Grove can use for you. Grove reads freely and asks before it changes anything.
          </p>
        </div>
        <label htmlFor="app-search" className="sr-only">
          Search apps
        </label>
        <input
          id="app-search"
          className="search-input page-intro__aside"
          placeholder="Search apps"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      <div className="security-banner">
        <Lock size={16} strokeWidth={2} aria-hidden="true" />
        <span>
          Logins stay on the computer that runs Grove. Your passwords and tokens are never shown on
          this page.
        </span>
      </div>
      {connectors.status === 'loading' && <Skeleton rows={3} label="Loading connectors" />}
      {connectors.status === 'error' && (
        <ErrorNote message={connectors.message} onRetry={connectors.reload} />
      )}
      {connectors.status === 'ready' && connectors.data.length === 0 && (
        <EmptyState>No connectors are set up yet.</EmptyState>
      )}
      {connectors.status === 'ready' &&
        SECTIONS.map(({ state, title }) => {
          const list = appsFrom(connectors.data).filter(
            (app) => app.state === state && matches(`${app.name} ${app.about}`),
          );
          if (list.length === 0) return null;
          return (
            <section key={state} className="connector-section">
              <h2 className="section-label">
                {title} · {list.length}
              </h2>
              <div className="connector-grid">
                {list.map((app) => (
                  <AppCard key={app.name} app={app} />
                ))}
              </div>
            </section>
          );
        })}
      {soon.length > 0 && (
        <section className="connector-section">
          <h2 className="section-label">Coming soon</h2>
          <div className="connector-grid">
            {soon.map((app) => (
              <div key={app.name} className="card connector-card connector-card--soon">
                <AppHead name={app.name} about={app.about} />
              </div>
            ))}
          </div>
        </section>
      )}
    </PageFrame>
  );
}

/** An app's logo, name and what it is for. */
function AppHead({ name, about }: { name: string; about: string }) {
  return (
    <>
      <AppIcon app={name} />
      <div className="connector-card__text">
        <strong>{name}</strong>
        <span>{about}</span>
      </div>
    </>
  );
}

/** One app: connected ones open to what Grove may do, the others to how to connect them. */
function AppCard({ app }: { app: ConnectedApp }) {
  const [open, setOpen] = useState(false);
  const connected = app.state === 'connected';
  const label = connected ? 'Permissions' : app.state === 'failed' ? 'Fix' : 'Connect';
  return (
    <div className={open ? 'card connector-card connector-card--open' : 'card connector-card'}>
      <AppHead name={app.name} about={app.about} />
      {connected && (
        <span className="connector-card__status">
          <i className="status-dot" aria-hidden="true" />
          Connected
        </span>
      )}
      <button
        type="button"
        className={connected ? 'btn-small' : 'btn-small btn-primary'}
        aria-expanded={open}
        aria-label={`${label} ${app.name}`}
        onClick={() => setOpen(!open)}
      >
        {open ? 'Close' : label}
      </button>
      {open && (connected ? <Permissions app={app} /> : <SetupSteps app={app} />)}
    </div>
  );
}

function Permissions({ app }: { app: ConnectedApp }) {
  return (
    <div className="connector-card__more">
      <ToolList title="Does freely (only reads)" tools={app.reads} />
      <ToolList title="Asks you first" tools={app.asks} />
    </div>
  );
}

function ToolList({ title, tools }: { title: string; tools: string[] }) {
  return (
    <div>
      <h3>
        {title} · {tools.length}
      </h3>
      <ul className="connector-tools">
        {tools.map((tool) => (
          <li key={tool}>{tool}</li>
        ))}
      </ul>
    </div>
  );
}

function SetupSteps({ app }: { app: ConnectedApp }) {
  return (
    <ol className="connector-card__more connector-steps">
      {app.setup.map((step) => (
        <li key={step.text}>
          {step.text}
          {step.command && <CopyCommand command={step.command} />}
        </li>
      ))}
    </ol>
  );
}

function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
    } catch {
      // Copying can be blocked (plain http on a phone); the command can still be selected.
      setCopied(false);
    }
  }

  return (
    <span className="connector-command">
      <code>{command}</code>
      <button type="button" className="btn-small" onClick={() => void copy()}>
        {copied ? 'Copied' : 'Copy'}
      </button>
    </span>
  );
}
