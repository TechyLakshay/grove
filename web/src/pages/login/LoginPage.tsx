import { useState, type FormEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ApiError, errorMessage, getSession, login } from '../../api/client';
import type { LoginState } from '../../app/RequireAuth';
import { useTheme } from '../../app/theme';
import { Orb } from '../../components/ui';
import { useLoad } from '../../lib/useLoad';
import './LoginPage.css';

const WRONG_PASSWORD = 401;

/** Only same-site paths are allowed as the place to go back to. */
function safeReturnPath(state: unknown): string {
  const from = (state as LoginState | null)?.from;
  if (typeof from !== 'string' || !from.startsWith('/') || from.startsWith('//')) return '/';
  return from === '/login' ? '/' : from;
}

/** The sign-in screen: one password, no navigation. */
export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { theme, toggle } = useTheme();
  const session = useLoad(getSession);
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const passwordMissing = session.status === 'ready' && !session.data.password_set;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password === '') return setError('Type your password first.');
    setBusy(true);
    setError(null);
    try {
      await login(password);
      navigate(safeReturnPath(location.state), { replace: true });
    } catch (caught) {
      const wrong = caught instanceof ApiError && caught.status === WRONG_PASSWORD;
      setError(wrong ? "That password isn't right. Try again." : errorMessage(caught));
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <div className="login__glow" aria-hidden="true" />
      <form className="login__card" onSubmit={submit} noValidate>
        <Orb size={64} glow />
        <div className="login__intro">
          <h1>Welcome back</h1>
          <p>Sign in to your Grove.</p>
        </div>
        {passwordMissing && (
          <p className="login__note" role="note">
            No password is set yet. In the Grove folder, run <code>uv run grove-web-password</code>,
            then come back here.
          </p>
        )}
        <div className="login__field">
          <label htmlFor="password">Password</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            aria-invalid={error !== null}
            aria-describedby={error ? 'login-error' : undefined}
          />
        </div>
        {error && (
          <p id="login-error" className="inline-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="login__submit" disabled={busy}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
        <p className="login__small">
          Only you can open this Grove. It runs on your own computer, and your data never leaves it.
        </p>
        <button type="button" className="login__theme" onClick={toggle}>
          {theme === 'dark' ? 'Light theme' : 'Dark theme'}
        </button>
      </form>
    </div>
  );
}
