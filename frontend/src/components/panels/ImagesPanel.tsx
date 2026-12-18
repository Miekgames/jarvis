import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * The image maker (2.2).
 *
 * What was the Workshop's wallpaper-pack maker, without the packs: pick
 * colours and a style, make one to six original images on this PC, see them,
 * and send them to your phone. Saying it works too: "make me a blue aurora
 * for my phone", "show my images", "send those images to my phone".
 *
 * Nothing here publishes anything; making only writes PNGs into JARVIS's own
 * images folder, and sending goes straight to your own device over Tailscale.
 */

interface Palette { slug: string; name: string; mood: string; dark: boolean; colors: string[] }
interface Catalogue { styles: Record<string, string>; palettes: Palette[]; root: string }
interface Made { name: string; title: string; size: string; kilobytes: number; made_at: string }
interface TailDevice { name: string; os: string; address: string; online: boolean; is_self: boolean }
interface SendResult { ok: boolean; sent: number; total: number }

const SIZES: [string, string][] = [
  ['desktop', 'Desktop'], ['4k', '4K'], ['ultrawide', 'Ultrawide'], ['phone', 'Phone'], ['tablet', 'Tablet'],
];

export function ImagesPanel() {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const [images, setImages] = useState<Made[]>([]);
  const [error, setError] = useState('');
  const [palette, setPalette] = useState('nebula');
  const [style, setStyle] = useState('');
  const [size, setSize] = useState('desktop');
  const [count, setCount] = useState(1);
  const [busy, setBusy] = useState(false);
  const [devices, setDevices] = useState<TailDevice[]>([]);
  const [sending, setSending] = useState('');
  const [sent, setSent] = useState<SendResult | null>(null);

  const load = useCallback(async () => {
    try {
      const [cat, list] = await Promise.all([
        api.get<Catalogue>('/business/catalogue'),
        api.get<{ images: Made[] }>('/business/images'),
      ]);
      setCatalogue(cat);
      setImages(list.images ?? []);
      setError('');
    } catch (exc) {
      setError((exc as Error).message);
    }
    try {
      const reply = await api.get<{ devices: TailDevice[] }>('/business/devices');
      setDevices((reply.devices ?? []).filter((d) => !d.is_self && d.online));
    } catch {
      setDevices([]);     // no Tailscale is a normal state, not an error
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // Images made by asking ("make me an image") show up here too.
  useEffect(() => {
    const onMade = () => void load();
    window.addEventListener('jarvis:images', onMade);
    return () => window.removeEventListener('jarvis:images', onMade);
  }, [load]);

  const make = async () => {
    setBusy(true);
    setError('');
    setSent(null);
    try {
      await api.post('/business/make', { palette, style: style || null, count, size });
      await load();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const send = async (names: string[], device: string) => {
    setSending(device);
    setSent(null);
    setError('');
    try {
      setSent(await api.post<SendResult>('/business/send-images', { names, device }));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : String(exc));
    } finally {
      setSending('');
    }
  };

  if (!catalogue) {
    return <p className="control__help">{error || 'Loading…'}</p>;
  }

  const chosen = catalogue.palettes.find((p) => p.slug === palette);
  const newest = images.slice(0, count).map((image) => image.name);

  return (
    <>
      <div className="control control--stack">
        <div className="control__label">Make an image</div>
        <div className="swatches">
          {catalogue.palettes.map((p) => (
            <button
              key={p.slug}
              className={`swatch ${palette === p.slug ? 'swatch--on' : ''}`}
              onClick={() => setPalette(p.slug)}
              title={`${p.name} — ${p.mood}`}
              aria-pressed={palette === p.slug}
            >
              <span className="swatch__strip">
                {p.colors.map((c) => <span key={c} style={{ background: c }} />)}
              </span>
              <span className="swatch__name">{p.name}</span>
            </button>
          ))}
        </div>

        <label className="control__row">
          <span className="control__key">Style</span>
          <select value={style} onChange={(e) => setStyle(e.target.value)}>
            <option value="">A mix</option>
            {Object.entries(catalogue.styles).map(([key, words]) => (
              <option key={key} value={key}>{key} — {words}</option>
            ))}
          </select>
        </label>
        <label className="control__row">
          <span className="control__key">Size</span>
          <select value={size} onChange={(e) => setSize(e.target.value)}>
            {SIZES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label className="control__row">
          <span className="control__key">How many</span>
          <input type="range" min={1} max={6} value={count}
                 onChange={(e) => setCount(Number(e.target.value))} />
          <span className="control__val">{count}</span>
        </label>
        {chosen && (
          <div className="control__help">{chosen.name} — {chosen.mood}, {chosen.dark ? 'dark' : 'light'}.</div>
        )}
        {error && <div className="control__help control__help--bad">{error}</div>}
        <button className="btn btn--primary" onClick={() => void make()} disabled={busy}>
          {busy ? 'Making…' : `Make ${count === 1 ? 'an image' : `${count} images`}`}
        </button>
        <div className="control__help">
          Saved to {catalogue.root}. Or just say “make me a blue aurora for my phone”.
        </div>
      </div>

      {images.length === 0 ? (
        <div className="control__help">No images yet.</div>
      ) : (
        <div className="control control--stack">
          <div className="control__label">Made so far</div>
          <div className="image-grid">
            {images.slice(0, 24).map((image) => (
              <a key={image.name} className="image-grid__item" href={`/api/business/images/${image.name}`}
                 target="_blank" rel="noreferrer" title={`${image.title} · ${image.size} · ${image.kilobytes} KB`}>
                <img src={`/api/business/images/${image.name}`} alt={image.title} loading="lazy" />
                <span>{image.title}</span>
              </a>
            ))}
          </div>
          {devices.length > 0 && (
            <div className="control__buttons">
              {devices.map((device) => (
                <button key={device.address} className="btn btn--small" disabled={!!sending}
                        onClick={() => void send(newest, device.address)}
                        title="Over Tailscale, straight to the device — nothing is uploaded anywhere">
                  {sending === device.address ? 'Sending…'
                    : `Send the newest ${newest.length === 1 ? '' : `${newest.length} `}to ${device.name}`}
                </button>
              ))}
            </div>
          )}
          {sent && (
            <div className={`control__help ${sent.ok ? '' : 'control__help--bad'}`}>
              {sent.sent} of {sent.total} sent.{sent.ok && ' Open Tailscale on that device to save them.'}
            </div>
          )}
        </div>
      )}
    </>
  );
}
