import { useEffect, useState } from 'react';

/** 3.0 (the owner's list 81): "where are my keys?" answered from room memory. The room picture they were last in,
 *  with them marked, and when and where. The picture comes from this PC only (the route refuses other devices), so
 *  on the phone the card has the words alone. Nothing is kept on the screen once the card closes. */

interface Found { item: string; name: string; where: string; when: string; box: number[]; rough: boolean;
  file: string; at: number }

export function RoomCard() {
  const [found, setFound] = useState<Found | null>(null);
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    const onFound = (event: Event) => {
      const data = (event as CustomEvent).detail as Partial<Found>;
      if (!data?.item) return;
      setBroken(false);
      setFound({ item: data.item, name: data.name ?? '', where: data.where ?? '', when: data.when ?? '',
                 box: Array.isArray(data.box) ? data.box.slice(0, 4).map(Number) : [], rough: !!data.rough,
                 file: data.file ?? '', at: Date.now() });
    };
    window.addEventListener('jarvis:room', onFound);
    return () => window.removeEventListener('jarvis:room', onFound);
  }, []);

  useEffect(() => {                                   // gone after two minutes, like the other small cards
    if (!found) return undefined;
    const timer = window.setTimeout(() => setFound(null), 120_000);
    return () => window.clearTimeout(timer);
  }, [found]);

  if (!found) return null;
  const [left, top, right, bottom] = found.box.length === 4 ? found.box : [0, 0, 0, 0];
  const marked = right - left > 1 && bottom - top > 1;
  return (
    <section className="room-card" aria-label={`Last seen: your ${found.item}`} aria-live="polite">
      <div className="vnote-card__head">
        <span className="vnote-card__title">Your {found.item}</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setFound(null)}>×</button>
      </div>
      <p className="room-card__when">Last seen {found.when}{found.where ? `, ${found.where}` : ''}.</p>
      {found.file && !broken ? (
        <div className="room-card__picture">
          <img src={`/api/room/picture/${encodeURIComponent(found.file)}`} alt={`The room, ${found.when}`}
               onError={() => setBroken(true)} />
          {marked ? (
            <div className={`room-card__mark${found.rough ? ' room-card__mark--rough' : ''}`}
                 style={{ left: `${left}%`, top: `${top}%`, width: `${right - left}%`, height: `${bottom - top}%` }}>
              <span>{found.name || found.item}</span>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="room-card__note">The picture is on the PC.</p>
      )}
    </section>
  );
}
