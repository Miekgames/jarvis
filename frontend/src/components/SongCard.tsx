import { useEffect, useState } from 'react';

import { api } from '../lib/api';

/** 3.0 (the owner's list 69): the song finder's answer. The song the web pages agree on, how many agreed, links to
 *  those pages, and a Play button only when Spotify is connected and has it. No lyrics are shown. */

interface Guess { song: string; artist: string; artists: string[]; votes: number; pages: { title: string; url: string }[] }
interface Found {
  words: string; about: boolean; best: Guess | null; others: Guess[]; searched: number;
  results: { title: string; url: string }[];
  spotify: { name: string; by: string; uri: string } | null; spotify_note: string;
}

export function SongCard() {
  const [found, setFound] = useState<Found | null>(null);
  const [played, setPlayed] = useState('');

  useEffect(() => {
    const shown = (event: Event) => {
      const next = (event as CustomEvent<Found>).detail;
      if (next && typeof next.words === 'string') {
        setFound(next);
        setPlayed('');
      }
    };
    window.addEventListener('jarvis:song', shown);
    return () => window.removeEventListener('jarvis:song', shown);
  }, []);

  if (!found) return null;
  const best = found.best;

  const play = async () => {
    if (!found.spotify) return;
    setPlayed('Starting it…');
    try {
      await api.post('/songs/play', { uri: found.spotify.uri });
      setPlayed('Playing on Spotify.');
    } catch (error) {
      setPlayed((error as Error).message || 'Spotify didn’t start it.');
    }
  };

  return (
    <section className="song" aria-label="Song finder">
      <div className="vnote-card__head">
        <span className="vnote-card__title">{found.about ? 'A song about…' : 'The song that goes…'}</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setFound(null)}>×</button>
      </div>
      <p className="song__words">“{found.words}”</p>
      {best ? (
        <>
          <p className="song__best"><b>{best.song}</b>{best.artist && <span> by {best.artist}</span>}</p>
          {!best.artist && best.artists.length > 1 && (
            <p className="song__sure">The pages name different singers ({best.artists.slice(0, 3).join(', ')}): some will be covers.</p>
          )}
          <p className="song__sure">{best.votes > 1 ? `${best.votes} of the ${found.searched} pages searched name it.` : 'One page names it.'}</p>
          {found.spotify && <p className="song__sure">On Spotify: {found.spotify.name}{found.spotify.by ? ` by ${found.spotify.by}` : ''}</p>}
          {found.spotify && (
            <button type="button" className="mini-action mini-action--on" onClick={() => void play()}>
              Play on Spotify
            </button>
          )}
          {found.spotify_note && <p className="song__sure">{found.spotify_note}</p>}
          {played && <p className="song__sure" role="status">{played}</p>}
          <ul className="song__pages">
            {best.pages.map((p) => <li key={p.url}><a href={p.url} target="_blank" rel="noopener noreferrer">{p.title}</a></li>)}
          </ul>
        </>
      ) : (
        <p className="song__sure">
          {found.others.length ? 'The pages don’t agree, so this isn’t sure:' : 'Nothing that came up named a song.'}
        </p>
      )}
      {found.others.length > 0 && (
        <ul className="song__others">
          {found.others.map((g) => <li key={`${g.song}-${g.artist}`}>{g.song}{g.artist ? ` by ${g.artist}` : ''}{g.votes > 1 ? ` (${g.votes} pages)` : ''}</li>)}
        </ul>
      )}
      {!best && found.results.length > 0 && (
        <ul className="song__pages">
          {found.results.map((r) => <li key={r.url}><a href={r.url} target="_blank" rel="noopener noreferrer">{r.title}</a></li>)}
        </ul>
      )}
    </section>
  );
}
