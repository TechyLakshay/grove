import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { getSession } from '../api/client';
import { ErrorNote, LeafLogo } from '../components/ui';
import { useLoad } from '../lib/useLoad';

/** Where the login page sends the owner back to after signing in. */
export type LoginState = { from?: string };

/** Shows the signed-in pages only when the session cookie is valid; otherwise goes to /login. */
export function RequireAuth() {
  const location = useLocation();
  const session = useLoad(getSession);
  const from = `${location.pathname}${location.search}`;

  if (session.status === 'loading') {
    return (
      <div className="auth-wait" role="status" aria-label="Checking your session">
        <LeafLogo size={48} />
      </div>
    );
  }
  if (session.status === 'error') {
    return (
      <div className="auth-wait auth-wait--error">
        <ErrorNote message={session.message} onRetry={session.reload} />
      </div>
    );
  }
  if (!session.data.authenticated) {
    const state: LoginState = { from };
    return <Navigate to="/login" replace state={state} />;
  }
  return <Outlet />;
}
