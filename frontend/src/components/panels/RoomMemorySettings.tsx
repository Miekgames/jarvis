import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Settings > Privacy > Room memory (3.0, the owner's list 81). While camera mode is on, a still is kept now and then
 * on this PC (data/room), so "where are my keys?" can be answered later. Off until switched on; "Forget the
 * pictures" deletes every one at once. What's shown is read back from /api/room after each change.
 */

interface Room { on: boolean; every_min: number; keep_days: number; pictures: number }

export function RoomMemorySettings() {
  const [room, setRoom] = useState<Room | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setRoom(await api.get<Room>('/room'));
      setError('');
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : (exc as Error).message);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const run = async (call: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await call();
      await load();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : (exc as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!room) return error ? <div className="control__help control__help--bad">Room memory: {error}</div> : null;
  return (
    <>
      <div className="control">
        <div>
          <div className="control__label">Room memory</div>
          <div className="control__help">
            While camera mode is on, keep a picture every {room.every_min} minutes (and when something new comes into
            view), so “where are my keys?” can be answered. They stay on this PC for {room.keep_days} days and are
            shown only on its screen. {room.pictures ? `${room.pictures} kept now.` : 'None kept yet.'}
          </div>
        </div>
        <button className={`switch ${room.on ? 'switch--on' : ''}`} aria-label="Room memory" aria-pressed={room.on}
                disabled={busy} onClick={() => void run(() => api.post('/room', { on: !room.on }))} />
      </div>
      {room.pictures ? (
        <div className="control">
          <div className="control__help">Delete every kept room picture now.</div>
          <button type="button" className="mini-action" disabled={busy}
                  onClick={() => void run(() => api.del('/room'))}>Forget the pictures</button>
        </div>
      ) : null}
      {error && <div className="control__help control__help--bad">{error}</div>}
    </>
  );
}
