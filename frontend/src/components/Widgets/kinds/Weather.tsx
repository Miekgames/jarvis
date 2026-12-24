import { useCallback, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { said } from '../../../state/widgets';
import { useFresh } from '../hooks';

interface Day { date: string; conditions: string; high: number; low: number; precipitation_chance: number | null }
type Weather = { ok: true; place: string; conditions: string; temperature: number; feels_like: number | null; unit: string;
                 forecast: Day[]; at: number }
  | { ok: false; message: string };

/** The weather now, for home or the place in its settings. The PC looks it up at most every 15 minutes. */
export function WeatherWidget({ widget }: KindProps) {
  const place = String(widget.settings.place ?? '');
  const [weather, setWeather] = useState<Weather | null>(null);

  const load = useCallback(async () => {
    try {
      setWeather(await api.get<Weather>(`/widgets/weather?place=${encodeURIComponent(place)}`));
    } catch (error) {
      setWeather({ ok: false, message: said(error) });
    }
  }, [place]);
  useFresh(load, ['jarvis:weather-place'], 15 * 60_000);

  if (!weather) return <p className="w-empty">Looking…</p>;
  if (!weather.ok) {
    return (
      <div className="w-empty">
        {weather.message} <button className="w-link" onClick={() => void load()}>Try again</button>
      </div>
    );
  }
  return (
    <div className="w-weather">
      <div className="w-weather__now">
        <span className="w-weather__temp">{Math.round(weather.temperature)}{weather.unit || '°'}</span>
        <span className="w-weather__what">
          {weather.conditions}
          <small>
            {weather.place}{weather.feels_like !== null && Math.round(weather.feels_like) !== Math.round(weather.temperature)
              ? ` · feels like ${Math.round(weather.feels_like)}°` : ''}
          </small>
        </span>
      </div>
      <div className="w-weather__days">
        {weather.forecast.slice(0, 5).map((day, i) => (
          <span key={day.date} title={`${day.conditions}${day.precipitation_chance != null ? `, ${day.precipitation_chance}% chance of rain or snow` : ''}`}>
            <b>{i === 0 ? 'Today' : new Date(`${day.date}T12:00`).toLocaleDateString([], { weekday: 'short' })}</b>
            {Math.round(day.high)}° <i>{Math.round(day.low)}°</i>
          </span>
        ))}
      </div>
    </div>
  );
}
