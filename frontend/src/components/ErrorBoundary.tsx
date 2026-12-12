import { Component, type ErrorInfo, type ReactNode } from 'react';

/**
 * Keeps one broken screen from taking the whole of JARVIS down.
 *
 * Without this, an error while drawing any screen unmounts everything and leaves only the blue
 * background. Now the screen that broke says so, with Try again and Reload JARVIS, and the rest
 * keeps working. Each error is also written to the PC's log (POST /api/client-error), so a crash on
 * the phone can be found afterwards.
 *
 * A screen whose file is gone (the page is from before an update, and the update replaced the file)
 * reloads the page once by itself: the fresh page has the new files.
 */
const RELOADED = 'jarvis-reloaded-for-update';

export function isStaleFile(error: unknown): boolean {
  const text = String((error as Error)?.message ?? error);
  return /dynamically imported module|Importing a module script failed|error loading dynamically imported module|ChunkLoadError|Loading chunk \S+ failed/i
    .test(text);
}

export function report(error: unknown, where: string, stack = ''): void {
  try {
    const body = JSON.stringify({
      where,
      message: String((error as Error)?.message ?? error).slice(0, 500),
      stack: (stack || String((error as Error)?.stack ?? '')).slice(0, 1500),
      page: document.querySelector<HTMLScriptElement>('script[src*="/assets/index-"]')?.src.split('/').pop() ?? '',
    });
    void fetch('/api/client-error', {
      method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body, keepalive: true,
    }).catch(() => undefined);
  } catch { /* reporting must never be the next crash */ }
}

/** Reload once for a missing file; true if it did (a second time in a minute it doesn't, to never loop). */
export function reloadForUpdate(): boolean {
  try {
    const last = Number(sessionStorage.getItem(RELOADED) || 0);
    if (Date.now() - last < 60_000) return false;
    sessionStorage.setItem(RELOADED, String(Date.now()));
  } catch { /* private mode: reload anyway, once per page */ }
  window.location.reload();
  return true;
}

interface Props { where: string; children: ReactNode; onClose?: () => void }
interface State { error: Error | null; reloading: boolean }

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, reloading: false };

  static getDerivedStateFromError(error: Error): State {
    return { error, reloading: false };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    report(error, this.props.where, `${error.stack ?? ''}\n${info.componentStack ?? ''}`);
    if (isStaleFile(error) && reloadForUpdate()) this.setState({ reloading: true });
  }

  componentDidUpdate(previous: Props): void {
    if (previous.where !== this.props.where && this.state.error) this.setState({ error: null });
  }

  render(): ReactNode {
    const { error, reloading } = this.state;
    if (!error) return this.props.children;
    const stale = isStaleFile(error);
    return (
      <div className="crash" role="alert">
        <div className="crash__title">
          {reloading ? 'JARVIS was updated: loading the new version…'
            : stale ? 'This screen is from an older version of JARVIS.'
              : `${this.props.where} hit a problem, so it was stopped. The rest of JARVIS is fine.`}
        </div>
        {!reloading && <div className="crash__detail">{stale ? 'Reload to get the new version.' : error.message}</div>}
        {!reloading && (
          <div className="crash__actions">
            {!stale && <button className="btn btn--small" onClick={() => this.setState({ error: null })}>Try again</button>}
            <button className="btn btn--small" onClick={() => window.location.reload()}>Reload JARVIS</button>
            {this.props.onClose && <button className="btn btn--small" onClick={this.props.onClose}>Close</button>}
          </div>
        )}
      </div>
    );
  }
}
