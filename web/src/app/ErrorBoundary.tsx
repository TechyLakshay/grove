import { Component, type ReactNode } from 'react';
import { ErrorNote } from '../components/ui';

type Props = { children: ReactNode };

/** Shows a message instead of a blank screen when a page crashes. */
export class ErrorBoundary extends Component<Props, { crashed: boolean }> {
  state = { crashed: false };

  static getDerivedStateFromError() {
    return { crashed: true };
  }

  render() {
    if (!this.state.crashed) return this.props.children;
    return (
      <div className="page-body">
        <ErrorNote
          message="This page could not be shown. If Grove was just updated, restart it (uv run grove), then try again."
          onRetry={() => window.location.reload()}
        />
      </div>
    );
  }
}
