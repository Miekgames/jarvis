import { useEffect, useState } from 'react';

import { api } from '../lib/api';

/** 3.0 (the owner's list 70): a video, part by part. The words come from a transcript pasted here, a subtitle file
 *  (.srt, .vtt) or a video or sound file on this PC heard by the speech-to-text already on it. JARVIS doesn't fetch
 *  YouTube captions (YouTube doesn't allow it); for a YouTube link the card says how to copy the transcript, and
 *  each part links to its moment in the video. */

interface Video { url: string; id: string; title: string; channel: string }
interface Part { start: number | null; at: string; title: string; said: string; first: string; link: string }
interface View {
  video: Video; source: string; parts: Part[]; overview: string; how: string; timed: boolean; length: string; summary: boolean;
}
interface Job { status: 'hearing' | 'described' | 'stopped' | 'failed'; name: string; done_s: number; total_s: number; message?: string }

const NO_VIDEO: Video = { url: '', id: '', title: '', channel: '' };

export function VideoBreakdown() {
  const [open, setOpen] = useState(false);
  const [video, setVideo] = useState<Video>(NO_VIDEO);
  const [view, setView] = useState<View | null>(null);
  const [text, setText] = useState('');
  const [job, setJob] = useState<Job | null>(null);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [hearing, setHearing] = useState<{ ok: boolean; problem: string } | null>(null);

  useEffect(() => {
    const opened = (event: Event) => {
      const detail = (event as CustomEvent<{ video?: Video }>).detail;
      setVideo(detail?.video ?? NO_VIDEO);
      setView(null);
      setProblem('');
      setOpen(true);
    };
    const described = (event: Event) => {
      const next = (event as CustomEvent<View>).detail;
      if (next && Array.isArray(next.parts)) {
        setView(next);
        if (next.video?.url) setVideo(next.video);
        setOpen(true);
        setBusy(false);
      }
    };
    const progress = (event: Event) => {
      const detail = (event as CustomEvent<{ job: Job }>).detail;
      if (detail?.job) {
        setJob(detail.job);
        setOpen(true);
      }
    };
    window.addEventListener('jarvis:video', opened);
    window.addEventListener('jarvis:video-breakdown', described);
    window.addEventListener('jarvis:video-progress', progress);
    return () => {
      window.removeEventListener('jarvis:video', opened);
      window.removeEventListener('jarvis:video-breakdown', described);
      window.removeEventListener('jarvis:video-progress', progress);
    };
  }, []);

  useEffect(() => {
    if (!open || hearing) return;
    api.get<{ hearing: boolean; problem: string }>('/videos/breakdown')
      .then((s) => setHearing({ ok: s.hearing, problem: s.problem }))
      .catch(() => setHearing({ ok: false, problem: '' }));
  }, [open, hearing]);

  if (!open) return null;

  const send = async (words: string, source: 'transcript' | 'subtitles') => {
    setBusy(true);
    setProblem('');
    try {
      const done = await api.post<View>('/videos/breakdown', { text: words, url: video.url, source });
      setView(done);
    } catch (error) {
      setProblem((error as Error).message || 'That didn’t work.');
    } finally {
      setBusy(false);
    }
  };

  const pick = async (file: File | undefined) => {
    if (!file) return;
    const lower = file.name.toLowerCase();
    if (lower.endsWith('.srt') || lower.endsWith('.vtt') || lower.endsWith('.txt')) {
      await send(await file.text(), 'subtitles');
      return;
    }
    setProblem('');
    try {
      const response = await api.raw('/videos/breakdown/file', {
        method: 'POST', body: file, headers: { 'X-Filename': file.name, 'Content-Type': 'application/octet-stream' },
      });
      if (!response.ok) {
        const said = await response.json().catch(() => ({}));
        setProblem((said as { detail?: string }).detail || `It didn’t start (${response.status}).`);
        return;
      }
      setJob(((await response.json()) as { job: Job }).job);
    } catch (error) {
      setProblem((error as Error).message || 'It didn’t start.');
    }
  };

  const hearingNow = job?.status === 'hearing';
  const youtube = !!video.id;

  return (
    <section className="videobd" aria-label="Video breakdown">
      <div className="vnote-card__head">
        <span className="vnote-card__title">{video.title || view?.video.title || 'Video breakdown'}</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      {video.channel && <p className="videobd__sub">{video.channel}</p>}

      {view ? (
        <>
          {view.overview && <p className="videobd__overview">{view.overview}</p>}
          {!view.summary && (
            <p className="videobd__note">The AI isn&rsquo;t running, so these are the first words of each part, not a summary.</p>
          )}
          <ol className="videobd__parts">
            {view.parts.map((p, i) => (
              <li key={`${i}-${p.at}`}>
                {p.at && p.link
                  ? <a className="videobd__at" href={p.link} target="_blank" rel="noopener noreferrer">{p.at}</a>
                  : <span className="videobd__at">{p.at}</span>}
                <span className="videobd__part">
                  {p.title && <b>{p.title}</b>}
                  <span>{p.said || `“${p.first}”`}</span>
                </span>
              </li>
            ))}
          </ol>
          <p className="videobd__note">
            From the {view.source}{view.length ? `, ${view.length} long` : ''}.{!view.timed ? ' It had no times in it, so the parts are by length.' : ''}
          </p>
          <button type="button" className="mini-action" onClick={() => setView(null)}>Another</button>
        </>
      ) : (
        <>
          {youtube ? (
            <p className="videobd__how">
              YouTube doesn&rsquo;t let other programs read its captions, so paste the transcript: under the video press
              &ldquo;…more&rdquo;, then <b>Show transcript</b>, select it all, copy, and paste it here.
            </p>
          ) : (
            <p className="videobd__how">Paste a transcript or subtitles, or pick a subtitle file (.srt, .vtt) or a video file on this PC.</p>
          )}
          <textarea className="videobd__paste" rows={6} value={text} placeholder="0:00 Paste the transcript here…"
                    onChange={(event) => setText(event.target.value)} />
          <div className="videobd__actions">
            <button type="button" className="mini-action mini-action--on" disabled={busy || text.trim().length < 20}
                    onClick={() => void send(text, 'transcript')}>
              {busy ? 'Working…' : 'Break it down'}
            </button>
            <label className="mini-action">
              Pick a file…
              <input type="file" hidden accept=".srt,.vtt,.txt,video/*,audio/*"
                     onChange={(event) => void pick(event.target.files?.[0])} />
            </label>
          </div>
          {hearing && !hearing.ok && hearing.problem && <p className="videobd__note">{hearing.problem}</p>}
        </>
      )}

      {job && job.status !== 'described' && (
        <div className="videobd__job" role="status">
          {hearingNow ? (
            <>
              <span>Hearing {job.name}: {job.total_s ? `${Math.min(100, Math.round((job.done_s * 100) / job.total_s))}%` : 'starting'}</span>
              {job.total_s > 0 && <span className="videobd__bar"><span style={{ width: `${Math.min(100, (job.done_s * 100) / job.total_s)}%` }} /></span>}
              <button type="button" className="mini-action" onClick={() => void api.post('/videos/breakdown/stop')}>Stop</button>
            </>
          ) : <span>{job.message || job.status}</span>}
        </div>
      )}
      {problem && <p className="videobd__note videobd__note--bad" role="status">{problem}</p>}
    </section>
  );
}
