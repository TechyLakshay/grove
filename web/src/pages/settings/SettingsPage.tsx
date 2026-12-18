import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { errorMessage, getHealth, logout, logoutEverywhere } from '../../api/client';
import type { Health } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { useAppData } from '../../app/appData';
import { useTheme, type Theme } from '../../app/theme';
import { Chip, ErrorNote, Skeleton } from '../../components/ui';
import { capitalize } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';
import './SettingsPage.css';

// Health values that mean a part of Grove is working.
const GOOD_HEALTH = new Set(['ok', 'up', 'running', 'connected', 'healthy']);

/** Appearance, models, security and system health. */
export function SettingsPage() {
  return (
    <PageFrame title="Settings">
      <div>
        <h1 className="page-title">Settings</h1>
        <p className="page-lead">
          How Grove looks, which models it uses, and how your data is kept safe.
        </p>
      </div>
      <div className="settings-columns">
        <div className="settings-column">
          <AppearanceSection />
          <ModelsSection />
        </div>
        <div className="settings-column">
          <SecuritySection />
          <HealthSection />
        </div>
      </div>
    </PageFrame>
  );
}

function AppearanceSection() {
  const { theme, setTheme } = useTheme();
  const { appearance } = useAppData();
  const options: { value: Theme; label: string }[] = [
    { value: 'light', label: 'Light' },
    { value: 'dark', label: 'Dark' },
  ];
  return (
    <section className="card settings-card">
      <h2 className="card-title">Appearance</h2>
      <div className="settings-row">
        <span>Theme</span>
        <div role="radiogroup" aria-label="Theme" className="segmented settings-row__end">
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={theme === option.value}
              onClick={() => setTheme(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>
      <div className="settings-row settings-row--last">
        <span>Name and character</span>
        <Link to="/customize" className="btn-small settings-row__end">
          Customize {appearance.name}
        </Link>
      </div>
    </section>
  );
}

function ModelsSection() {
  return (
    <section className="card settings-card">
      <h2 className="card-title">Models</h2>
      <p className="settings-note">
        Models are set in <code>config/models.yaml</code>. Keys stay in <code>.env</code> and are
        never shown here.
      </p>
    </section>
  );
}

function SecuritySection() {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmAll, setConfirmAll] = useState(false);

  async function signOut(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      navigate('/login', { replace: true });
    } catch (caught) {
      setError(errorMessage(caught));
      setBusy(false);
    }
  }

  return (
    <section className="card settings-card">
      <h2 className="card-title">Security</h2>
      <div className="settings-row">
        <span className="settings-row__stack">
          <span>Password</span>
          <span className="settings-row__hint">
            To change it, run <code>uv run grove-web-password</code> on this computer.
          </span>
        </span>
      </div>
      <div className="settings-row">
        <span className="settings-row__stack">
          <span>This browser</span>
          <span className="settings-row__hint">Signed in now</span>
        </span>
        <button
          type="button"
          className="btn-small settings-row__end"
          disabled={busy}
          onClick={() => signOut(logout)}
        >
          Sign out
        </button>
      </div>
      <div className="settings-actions">
        {confirmAll ? (
          <>
            <span className="settings-row__hint">Sign out on every device, this one too?</span>
            <button
              type="button"
              className="btn-secondary btn-danger"
              disabled={busy}
              onClick={() => signOut(logoutEverywhere)}
            >
              Yes, sign out everywhere
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => setConfirmAll(false)}
            >
              Cancel
            </button>
          </>
        ) : (
          <button type="button" className="btn-secondary" onClick={() => setConfirmAll(true)}>
            Sign out everywhere
          </button>
        )}
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      <div className="settings-row settings-row--last">
        <span>Everything stays on this computer</span>
        <span className="settings-row__end">
          <Chip tone="ok">Self-hosted</Chip>
        </span>
      </div>
    </section>
  );
}

function HealthSection() {
  const health = useLoad(getHealth);
  return (
    <section className="card settings-card">
      <div className="settings-card__head">
        <h2 className="card-title">System health</h2>
        {health.status === 'ready' && (
          <Chip tone={health.data.status === 'ok' ? 'ok' : 'bad'}>
            {health.data.status === 'ok' ? 'All good' : 'Something is wrong'}
          </Chip>
        )}
        <button type="button" className="btn-small settings-row__end" onClick={health.reload}>
          Check again
        </button>
      </div>
      {health.status === 'loading' && <Skeleton rows={3} label="Checking health" />}
      {health.status === 'error' && <ErrorNote message={health.message} onRetry={health.reload} />}
      {health.status === 'ready' && <HealthRows health={health.data} />}
    </section>
  );
}

function HealthRows({ health }: { health: Health }) {
  const parts = [
    { label: 'Database', value: health.database },
    { label: 'Redis', value: health.redis },
    { label: 'Background worker', value: health.worker },
  ];
  return (
    <>
      {parts.map((part, index) => {
        const good = GOOD_HEALTH.has(part.value.toLowerCase());
        return (
          <div
            key={part.label}
            className={
              index === parts.length - 1 ? 'settings-row settings-row--last' : 'settings-row'
            }
          >
            <span
              className={good ? 'health-dot' : 'health-dot health-dot--bad'}
              aria-hidden="true"
            />
            <span>{part.label}</span>
            <span className="settings-row__end settings-row__hint">{capitalize(part.value)}</span>
          </div>
        );
      })}
    </>
  );
}
