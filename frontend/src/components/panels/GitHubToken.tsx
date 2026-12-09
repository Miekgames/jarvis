import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * The owner's GitHub token, for publishing sites to GitHub Pages (stage 7).
 *
 * JARVIS never signs in to GitHub: the owner makes a token on github.com and
 * pastes it here, at the PC only. The server checks it with GitHub, then keeps
 * it sealed with Windows' own encryption; it's never sent back to this page.
 * Removing it works from anywhere, at once.
 */

interface Status { source: '' | 'env' | 'vault'; connected: boolean; account: string; message: string; at_the_pc: boolean }

export function GitHubToken({ onChange }: { onChange?: () => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try { setStatus(await api.get<Status>('/dev/github')); } catch { /* transient */ }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const save = async () => {
    setBusy(true);
    setNote('');
    try {
      const saved = await api.post<{ login: string; scopes: string[]; fine_grained: boolean }>(
        '/dev/github/token', { token });
      setToken('');
      setNote(`Saved and sealed. Signed in to GitHub as ${saved.login}.`
        + (!saved.fine_grained && !saved.scopes.some((s) => s === 'repo' || s === 'public_repo')
          ? ' This token has no public_repo scope, so publishing will fail: make one with it.' : '')
        + (!saved.fine_grained && !saved.scopes.includes('workflow')
          ? ' Without the workflow scope, iPhone builds will fail.' : ''));
    } catch (err) {
      setNote(err instanceof ApiError ? err.message : 'It could not be saved.');
    }
    setBusy(false);
    await load();
    onChange?.();
  };

  const remove = async () => {
    setBusy(true);
    try {
      const done = await api.del<{ removed: boolean }>('/dev/github/token');
      setNote(done.removed ? 'Removed. JARVIS can no longer publish to GitHub.' : 'There was no saved token.');
    } catch (err) {
      setNote(err instanceof ApiError ? err.message : 'It could not be removed.');
    }
    setBusy(false);
    await load();
    onChange?.();
  };

  if (!status) return null;
  return (
    <div className="row__sub" style={{ marginTop: 6 }}>
      {status.source === 'env' && <div>Using GITHUB_TOKEN from .env. Change or remove it there.</div>}
      {status.source === 'vault' && (
        <div>
          A token is saved (encrypted){status.account ? `, for ${status.account}` : ''}.{' '}
          <button className="mini-action mini-action--danger" disabled={busy} onClick={() => void remove()}>
            Remove token
          </button>
        </div>
      )}
      {status.source === '' && (status.at_the_pc ? (
        <>
          <div>
            For publishing sites to GitHub Pages and building iPhone apps. JARVIS never signs in to GitHub: make a token at{' '}
            <a href="https://github.com/settings/tokens/new?scopes=public_repo,workflow&description=JARVIS"
               target="_blank" rel="noreferrer">github.com/settings/tokens</a>{' '}
            (classic, with the <b>public_repo</b> and <b>workflow</b> scopes and an expiry date), then paste it here. public_repo publishes sites; workflow lets GitHub build iPhone apps. It's checked
            with GitHub, then stored encrypted on this PC and never shown again.
          </div>
          <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
            <input type="password" autoComplete="off" spellCheck={false} placeholder="ghp_…"
                   value={token} onChange={(e) => setToken(e.target.value)} style={{ flex: 1 }} />
            <button className="mini-action" disabled={busy || token.trim().length < 20} onClick={() => void save()}>
              {busy ? 'Checking…' : 'Save token'}
            </button>
          </div>
        </>
      ) : (
        <div>A GitHub token can only be added at the PC itself.</div>
      ))}
      {note && <div style={{ marginTop: 4 }}>{note}</div>}
    </div>
  );
}
