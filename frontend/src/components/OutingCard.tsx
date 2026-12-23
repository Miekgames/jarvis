import { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';

import { api } from '../lib/api';

/** 3.0 (the owner's list 68): the outing planner. A dark OpenStreetMap map flies in to a red pin on the first stop,
 *  with a photo card; "show me more" (or the button) opens a grid of the photos; under it, the plan for the night.
 *  All of it is what the server found (services/outings.py): OpenStreetMap's places as mapped, Wikimedia Commons
 *  photos with their authors and licences, and walks worked out from the map. No ratings: there are none to show. */

interface Stop {
  id: string; name: string; kind: string; what: string; lat: number; lon: number; cuisine: string; street: string;
  hours: string; website: string; osm: string; at?: string; walk?: string;
}
interface Photo { src: string; page: string; title: string; by: string; licence: string }
interface Plan {
  area: { name: string; lat: number; lon: number }; what: string; night_out: boolean; stops: Stop[]; others: Stop[];
  photos: Photo[]; credits: string; count: number;
}
interface MapConfig { tiles: string; attribution: string; max_zoom: number }

function credit(photo: Photo): string {
  return `${photo.by}${photo.licence ? `, ${photo.licence}` : ''}, Wikimedia Commons`;
}

export function OutingCard() {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [more, setMore] = useState(false);
  const [config, setConfig] = useState<MapConfig | null>(null);
  const holder = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const opened = (event: Event) => {
      const next = (event as CustomEvent<Plan>).detail;
      if (next && Array.isArray(next.stops) && next.stops.length) {
        setPlan(next);
        setMore(false);
      }
    };
    const grid = () => setMore(true);
    window.addEventListener('jarvis:outing', opened);
    window.addEventListener('jarvis:outing-more', grid);
    return () => {
      window.removeEventListener('jarvis:outing', opened);
      window.removeEventListener('jarvis:outing-more', grid);
    };
  }, []);

  useEffect(() => {
    if (!plan || config) return;
    api.get<MapConfig>('/directions/config').then(setConfig).catch(() => setConfig({ tiles: '', attribution: '', max_zoom: 19 }));
  }, [plan, config]);

  // The map: from the whole world down to the first stop, its red pin, and the walk between the stops.
  useEffect(() => {
    if (!plan || !config || !holder.current) return undefined;
    const map = L.map(holder.current, { zoomControl: false, attributionControl: true }).setView([plan.area.lat, plan.area.lon], 4);
    map.attributionControl.setPrefix('<a href="https://leafletjs.com" target="_blank" rel="noopener">Leaflet</a>');
    if (config.tiles) {
      // The map's credit, without the route server's: no route is drawn from it here.
      const credit = config.attribution.replace(/ · routes by <a[^>]*>[^<]*<\/a>/, '');
      L.tileLayer(config.tiles, { maxZoom: config.max_zoom || 19, attribution: credit, className: 'outing__tiles' }).addTo(map);
    } else if (config.attribution) {
      map.attributionControl.addAttribution(config.attribution);
    }
    const [first, ...rest] = plan.stops;
    plan.others.forEach((p) => L.circleMarker([p.lat, p.lon], { radius: 4, color: '#5ac8fa', weight: 1, fillOpacity: 0.35 })
      .bindTooltip(p.name).addTo(map));
    rest.forEach((s, i) => L.circleMarker([s.lat, s.lon], { radius: 7, color: '#5ac8fa', weight: 2, fillOpacity: 0.8 })
      .bindTooltip(`${i + 2}. ${s.name}`).addTo(map));
    if (plan.stops.length > 1) {
      L.polyline(plan.stops.map((s) => [s.lat, s.lon] as [number, number]), { color: '#5ac8fa', weight: 2, dashArray: '4 6' }).addTo(map);
    }
    const pin = L.divIcon({ className: 'outing__pin', html: '<span></span>', iconSize: [22, 30], iconAnchor: [11, 30] });
    L.marker([first.lat, first.lon], { icon: pin, title: first.name }).addTo(map);
    const fly = window.setTimeout(() => {
      map.invalidateSize();
      map.flyTo([first.lat, first.lon], plan.stops.length > 1 ? 16 : 17, { duration: 2.6 });
    }, 250);
    return () => {
      window.clearTimeout(fly);
      map.remove();
    };
  }, [plan, config]);

  if (!plan) return null;
  const first = plan.stops[0];
  const photo = plan.photos[0];

  return (
    <section className="outing" aria-label="Outing plan">
      <div className="vnote-card__head">
        <span className="vnote-card__title">{plan.night_out ? `A night out in ${plan.area.name}` : `${plan.what} in ${plan.area.name}`}</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setPlan(null)}>×</button>
      </div>
      <div className="outing__stage">
        <div className="outing__map" ref={holder} />
        <div className="outing__photo">
          {photo ? (
            <a href={photo.page} target="_blank" rel="noopener noreferrer">
              <img src={photo.src} alt={photo.title} loading="lazy" />
            </a>
          ) : <div className="outing__nophoto">No photos on Wikimedia Commons near here.</div>}
          <div className="outing__photo-text">
            <b>{first.name}</b>
            <span>{[first.cuisine, first.street].filter(Boolean).join(' · ')}</span>
            {photo && <span className="outing__credit">Photo near here: {credit(photo)}</span>}
            {plan.photos.length > 1 && (
              <button type="button" className="mini-action" onClick={() => setMore((m) => !m)}>
                {more ? 'Fewer photos' : `Show me more (${plan.photos.length})`}
              </button>
            )}
          </div>
        </div>
      </div>

      {more && (
        <div className="outing__grid">
          {plan.photos.map((p) => (
            <figure key={p.src}>
              <a href={p.page} target="_blank" rel="noopener noreferrer"><img src={p.src} alt={p.title} loading="lazy" /></a>
              <figcaption>{credit(p)}</figcaption>
            </figure>
          ))}
          <p className="outing__note">Photos taken near {first.name}: they may not show the place itself.</p>
        </div>
      )}

      <ol className="outing__plan">
        {plan.stops.map((s, i) => (
          <li key={s.id}>
            {s.at && <span className="outing__at">{s.at}</span>}
            <span className="outing__stop">
              <b>{i + 1}. {s.what}: <a href={s.website || s.osm} target="_blank" rel="noopener noreferrer">{s.name}</a></b>
              {s.walk && <span className="outing__walk">{s.walk} from the last stop</span>}
              <span className="outing__hours">{s.hours ? `OpenStreetMap says: ${s.hours}` : 'Opening hours not mapped'}</span>
            </span>
          </li>
        ))}
      </ol>
      <p className="outing__note">
        {plan.night_out ? 'Suggested times; nothing is booked. ' : ''}
        {plan.others.length ? `${plan.others.length} more nearby on the map. ` : ''}{plan.credits}
      </p>
    </section>
  );
}
