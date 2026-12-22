import { Lock } from 'lucide-react';
import { useState } from 'react';
import { getConnectors } from '../../api/client';
import type { Connector } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { Chip, EmptyState, ErrorNote, Skeleton, type ChipTone } from '../../components/ui';
import { capitalize, readableName } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';
import './ConnectorsPage.css';

// A letter tile per app (never another company's logo).
const TILES: Record<string, { letter: string; colour: string }> = {
  google: { letter: 'G', colour: '#3A6FD8' },
  slack: { letter: 'S', colour: '#B0346F' },
  calculator: { letter: '=', colour: '#4E5A55' },
  web_search: { letter: 'W', colour: '#14805E' },
  browser: { letter: 'B', colour: '#6A55D8' },
};
const DEFAULT_TILE_COLOUR = '#4E5A55';

const STATE_CHIPS: Record<Connector['state'], { tone: ChipTone; label: string }> = {
  connected: { tone: 'ok', label: 'Connected' },
  failed: { tone: 'bad', label: 'Not working' },
  disabled: { tone: 'plain', label: 'Not connected' },
};

const COMING_SOON = [
  {
    letter: 'S',
    colour: '#1F8A4C',
    name: 'Google Sheets',
    text: 'Log expenses, read your trackers',
  },
  { letter: 'G', colour: '#24292F', name: 'GitHub', text: 'Your repos, issues and pull requests' },
  { letter: 'N', colour: '#3D3D3D', name: 'Notion', text: 'Pages and databases' },
  { letter: 'S', colour: '#7B3FA0', name: 'Slack', text: 'Messages and channels' },
];

const SECTIONS: { state: Connector['state']; title: string }[] = [
  { state: 'connected', title: 'Connected' },
  { state: 'failed', title: 'Needs attention' },
  { state: 'disabled', title: 'Not connected' },
];

/** The apps Grove can use, what each may read freely, and what needs approval. */
export function ConnectorsPage() {
  const connectors = useLoad(getConnectors);
  const [search, setSearch] = useState('');
  const needle = search.trim().toLowerCase();
  const matches = (text: string) => needle === '' || text.toLowerCase().includes(needle);

  return (
    <PageFrame title="Connectors">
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
        <Lock size={22} strokeWidth={2} aria-hidden="true" />
        <span>
          Logins are saved encrypted on your computer. Grove never shows or sends your passwords or
          tokens, not even to this page. You can remove access any time.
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
          const list = connectors.data.filter(
            (connector) =>
              connector.state === state && matches(`${connector.name} ${connector.description}`),
          );
          if (list.length === 0) return null;
          return (
            <section key={state} className="connector-section">
              <h2 className="section-label">
                {title} · {list.length}
              </h2>
              <div className="connector-grid">
                {list.map((connector) => (
                  <ConnectorCard key={connector.name} connector={connector} />
                ))}
              </div>
            </section>
          );
        })}
      <section className="connector-section">
        <h2 className="section-label">Coming soon</h2>
        <div className="connector-grid">
          {COMING_SOON.filter((app) => matches(`${app.name} ${app.text}`)).map((app) => (
            <div key={app.name} className="card connector-soon">
              <AppTile letter={app.letter} colour={app.colour} />
              <div className="connector-card__text">
                <div className="connector-card__name">{app.name}</div>
                <div className="connector-card__description">{app.text}</div>
              </div>
              <button type="button" className="btn-small" disabled>
                Soon
              </button>
            </div>
          ))}
        </div>
      </section>
    </PageFrame>
  );
}

function AppTile({ letter, colour }: { letter: string; colour: string }) {
  return (
    <span className="app-tile" aria-hidden="true" style={{ background: colour }}>
      {letter}
    </span>
  );
}

function ConnectorCard({ connector }: { connector: Connector }) {
  const tile = TILES[connector.name] ?? {
    letter: connector.name.charAt(0).toUpperCase(),
    colour: DEFAULT_TILE_COLOUR,
  };
  const chip = STATE_CHIPS[connector.state] ?? { tone: 'plain', label: connector.state };
  const reads = connector.tools
    .filter((tool) => tool.read_only)
    .map((tool) => readableName(tool.name).toLowerCase());
  const asks = connector.tools
    .filter((tool) => !tool.read_only)
    .map((tool) => readableName(tool.name).toLowerCase());
  return (
    <div className="card connector-card">
      <div className="connector-card__top">
        <AppTile letter={tile.letter} colour={tile.colour} />
        <div className="connector-card__text">
          <div className="connector-card__name">{readableName(connector.name)}</div>
          <div className="connector-card__state">
            <Chip tone={chip.tone}>{chip.label}</Chip>
          </div>
        </div>
      </div>
      {connector.description && (
        <p className="connector-card__description">{capitalize(connector.description)}</p>
      )}
      <div className="connector-card__line">
        <span className="connector-card__key">Reads freely: </span>
        {reads.length > 0 ? reads.join(', ') : 'nothing'}
      </div>
      <div className="connector-card__line">
        <span className="connector-card__key">Asks you first: </span>
        {asks.length > 0 ? asks.join(', ') : 'nothing: it only reads'}
      </div>
      {connector.name === 'google' && connector.state !== 'connected' && <GoogleSetupStep />}
    </div>
  );
}

function GoogleSetupStep() {
  return (
    <p className="connector-card__step">
      To connect Google, run <code>uv run grove-google-login</code> in the Grove folder on this
      computer, then restart Grove.
    </p>
  );
}
