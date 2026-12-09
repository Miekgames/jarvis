/**
 * The navigation map: OpenStreetMap tiles drawn by Leaflet, the route, where
 * the phone is, and the turn picked in the list. Loaded only when Directions
 * opens, so the rest of JARVIS doesn't carry it.
 *
 * Tile policy (operations.osmfoundation.org/policies/tiles): the standard
 * https address from the backend's config (not hard-coded here), visible
 * attribution, the browser's own User-Agent and Referer left as they are,
 * and only the tiles in view: no prefetching, no offline saving.
 */
import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';

import type { LatLon, NavRoute } from '../lib/navmath';

export interface MapConfig { tiles: string; attribution: string; max_zoom: number }
export interface Fix { lat: number; lon: number; accuracy: number; speed?: number | null }

interface Props {
  config: MapConfig;
  route: NavRoute | null;
  position: Fix | null;
  follow: boolean;
  focus: LatLon | null;
  onTileError: () => void;
}

const accent = () => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#5ad2ff';

export default function NavMap({ config, route, position, follow, focus, onTileError }: Props) {
  const holder = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const routeLayer = useRef<L.LayerGroup | null>(null);
  const me = useRef<{ dot: L.CircleMarker; ring: L.Circle } | null>(null);
  const errorRef = useRef(onTileError);
  errorRef.current = onTileError;

  // The map itself, once.
  useEffect(() => {
    if (!holder.current) return;
    const map = L.map(holder.current, { zoomControl: true, attributionControl: true, worldCopyJump: true })
      .setView([20, 0], 2);
    map.attributionControl.setPrefix('<a href="https://leafletjs.com" target="_blank" rel="noopener">Leaflet</a>');
    if (config.tiles) {
      L.tileLayer(config.tiles, { maxZoom: config.max_zoom || 19, attribution: config.attribution })
        .on('tileerror', () => errorRef.current())
        .addTo(map);
    } else {
      map.attributionControl.addAttribution(config.attribution);
    }
    routeLayer.current = L.layerGroup().addTo(map);
    mapRef.current = map;
    // The overlay finishes laying out after this runs.
    const settle = window.setTimeout(() => map.invalidateSize(), 60);
    const onResize = () => map.invalidateSize();
    window.addEventListener('resize', onResize);
    return () => {
      window.clearTimeout(settle);
      window.removeEventListener('resize', onResize);
      map.remove();
      mapRef.current = null;
      routeLayer.current = null;
      me.current = null;
    };
  }, [config.tiles, config.attribution, config.max_zoom]);

  // The route, and fitting it in view when it changes.
  useEffect(() => {
    const map = mapRef.current;
    const layer = routeLayer.current;
    if (!map || !layer) return;
    layer.clearLayers();
    if (!route || route.geometry.length < 2) return;
    const colour = accent();
    L.polyline(route.geometry, { color: '#04070d', weight: 9, opacity: 0.55 }).addTo(layer);
    L.polyline(route.geometry, { color: colour, weight: 6, opacity: 0.95 }).addTo(layer);
    L.circleMarker([route.start.lat, route.start.lon], { radius: 7, color: '#ffffff', weight: 2, fillColor: colour, fillOpacity: 1 })
      .bindTooltip(`From: ${route.start.name}`).addTo(layer);
    L.circleMarker([route.end.lat, route.end.lon], { radius: 9, color: '#ffffff', weight: 2, fillColor: '#ff6b6b', fillOpacity: 1 })
      .bindTooltip(`To: ${route.end.name}`).addTo(layer);
    if (!follow) map.fitBounds(L.latLngBounds(route.geometry), { padding: [28, 28] });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refit only for a new route
  }, [route]);

  // Where the phone is.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (!position) {
      if (me.current) { me.current.dot.remove(); me.current.ring.remove(); me.current = null; }
      return;
    }
    const at: L.LatLngExpression = [position.lat, position.lon];
    if (!me.current) {
      me.current = {
        ring: L.circle(at, { radius: position.accuracy || 10, color: accent(), weight: 1, opacity: 0.5, fillOpacity: 0.12 }).addTo(map),
        dot: L.circleMarker(at, { radius: 8, color: '#ffffff', weight: 3, fillColor: '#2f8cff', fillOpacity: 1 }).addTo(map),
      };
    } else {
      me.current.dot.setLatLng(at);
      me.current.ring.setLatLng(at).setRadius(position.accuracy || 10);
    }
    if (follow) map.setView(at, Math.max(map.getZoom(), 16), { animate: true });
  }, [position, follow]);

  // A turn picked from the list.
  useEffect(() => {
    const map = mapRef.current;
    if (map && focus) map.setView(focus, 17, { animate: true });
  }, [focus]);

  return <div className="nav__map" ref={holder} role="region" aria-label="Map" />;
}
