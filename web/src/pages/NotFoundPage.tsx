import { Link } from 'react-router-dom';
import { PageFrame } from '../app/AppShell';

/** Shown for an address Grove doesn't know. */
export function NotFoundPage() {
  return (
    <PageFrame title="Not found">
      <div>
        <h1 className="page-title">Nothing here</h1>
        <p className="page-lead">
          This page doesn't exist. <Link to="/">Go back home</Link>.
        </p>
      </div>
    </PageFrame>
  );
}
