import { useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { deskCan, type DeskItem } from '../../lib/desk';
import { forThisScreen } from '../../lib/screen';
import { useStore } from '../../state/store';

/**
 * 3.0 the virtual desk's menu, in Settings: the choices that open round your hand when you close it. Each is a short
 * label and the words it says (anything JARVIS understands, routines too). Saved on the PC, so every screen's desk
 * has the same menu; JARVIS checks it the same way it checks "add … to my desk menu".
 */
interface DeskInfo { menu: DeskItem[]; usual: DeskItem[]; max: number; label_max: number; say_max: number;
  everywhere?: boolean; everywhere_screen?: string }

export function DeskSettings() {
  const deskOn = useStore((s) => s.deskOn);
  const notify = useStore((s) => s.notify);
  const [info, setInfo] = useState<DeskInfo | null>(null);
  const [items, setItems] = useState<DeskItem[]>([]);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const everywhere = useStore((s) => s.deskEverywhere);
  const [switching, setSwitching] = useState(false);

  useEffect(() => {
    api.get<DeskInfo>('/desk')
      .then((found) => { setInfo(found); setItems(found.menu); useStore.setState({ deskEverywhere: !!found.everywhere && forThisScreen(found.everywhere_screen) });
      })
      .catch((error) => setProblem(error instanceof ApiError ? error.message : 'The desk menu didn’t load.'));
  }, []);

  const save = async (menu: DeskItem[]) => {
    setSaving(true);
    try {
      const saved = await api.put<{ menu: DeskItem[] }>('/desk/menu', { menu });
      setItems(saved.menu);
      setInfo((now) => (now ? { ...now, menu: saved.menu } : now));
      useStore.setState({ deskMenu: saved.menu });
      setProblem('');
      notify('Desk menu saved.');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'The desk menu wasn’t saved.');
    } finally {
      setSaving(false);
    }
  };

  // 3.0: the hand as the PC's real mouse, in every app.
  const setEverywhere = async (on: boolean) => {
    setSwitching(true);
    try {
      const done = await api.post<{ everywhere: boolean; message: string }>('/desk/everywhere', { on });
      useStore.setState({ deskEverywhere: !!done.everywhere });
      notify(done.message);
      setProblem('');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'That didn’t change.');
    } finally {
      setSwitching(false);
    }
  };

  const change = (i: number, field: keyof DeskItem, value: string) =>
    setItems((now) => now.map((item, j) => (j === i ? { ...item, [field]: value } : item)));
  const changed = !!info && JSON.stringify(items) !== JSON.stringify(info.menu);
  const here = !deskCan() ? 'This isn’t a PC screen, so the desk isn’t here: it’s on the PC.'
    : deskOn ? 'On this screen it’s watching now: the sign at the top right turns it off.'
    : 'On this screen it’s off: the Desk button on the top bar turns it on.';

  return (
    <div className="panel__section">
      <div className="panel__section-title">Virtual desk</div>
      <p style={{ fontSize: '0.76rem', color: 'var(--ink-soft)', marginBottom: '0.6rem' }}>
        With the desk on, the PC’s camera watches your hand. Close it, and these choices open in a circle round your
        hand; move onto one and hold still to pick it. It’s the same as saying its words, so anything that asks first
        still asks. Over a button, closing your hand clicks it instead. What the camera sees stays on this PC. {here}
      </p>
      {deskCan() && (
        <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'flex-start', fontSize: '0.76rem', margin: '0 0 0.7rem' }}>
          <input type="checkbox" checked={everywhere} disabled={switching}
                 onChange={(e) => void setEverywhere(e.target.checked)} />
          <span>Use my hand as the mouse in every app: hold up an open hand to start, move it to move the pointer,
            close it to click. Touching the real mouse takes it back. Needs “Remote control” in Permissions.</span>
        </label>
      )}
      {info === null && !problem && <div className="empty">Loading…</div>}
      {items.map((item, i) => (
        <div key={i} style={{ display: 'flex', gap: '0.4rem', marginBottom: '0.4rem', alignItems: 'center' }}>
          <input className="text-input" style={{ width: '7.5rem' }} value={item.label} placeholder="Label"
                 maxLength={info?.label_max ?? 24} aria-label={`Choice ${i + 1}: label`}
                 onChange={(e) => change(i, 'label', e.target.value)} />
          <input className="text-input" style={{ flex: 1, maxWidth: 'none' }} value={item.say}
                 placeholder="What it says, e.g. play my study playlist" maxLength={info?.say_max ?? 120}
                 aria-label={`Choice ${i + 1}: what it says`} onChange={(e) => change(i, 'say', e.target.value)} />
          <button className="btn btn--small" disabled={items.length <= 1}
                  onClick={() => setItems((now) => now.filter((_, j) => j !== i))}
                  title={items.length <= 1 ? 'The desk needs at least one choice' : 'Take this one off'}>Remove</button>
        </div>
      ))}
      {info && (
        <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap', marginTop: '0.5rem' }}>
          <button className="btn btn--small" disabled={items.length >= info.max}
                  title={items.length >= info.max ? `Up to ${info.max} choices, so they stay easy to reach` : ''}
                  onClick={() => setItems((now) => [...now, { label: '', say: '' }])}>Add a choice</button>
          <button className="btn btn--small btn--primary" disabled={!changed || saving}
                  onClick={() => void save(items)}>{saving ? 'Saving…' : 'Save the menu'}</button>
          <button className="btn btn--small" disabled={saving}
                  onClick={() => void save(info.usual)}>Put back the usual ones</button>
        </div>
      )}
      {problem && <p style={{ fontSize: '0.74rem', color: 'var(--warn)', marginTop: '0.5rem' }}>{problem}</p>}
    </div>
  );
}
