import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { onPhone } from '../lib/phone';

/** 3.0 (the owner's list 23): the file finder's results -- "find my maths homework" -- each with Open and Show in
 *  folder. The buttons run the open_found_file tool on the PC (permissions, the file check, the audit log), by the
 *  file's number in the list, never by a path sent from here. */

interface FoundFile { number: number; name: string; folder: string; when: string; size: string; kind: string }
interface Found { asked?: string; close?: boolean; items?: FoundFile[] }

const ICON: Record<string, string> = {
  pdf: '📕', doc: '📄', docx: '📄', txt: '📄', md: '📄', odt: '📄', rtf: '📄',
  xlsx: '📊', xls: '📊', csv: '📊', ods: '📊', pptx: '📽️', ppt: '📽️',
  jpg: '🖼️', jpeg: '🖼️', png: '🖼️', gif: '🖼️', webp: '🖼️', heic: '🖼️', bmp: '🖼️',
  mp4: '🎬', mov: '🎬', mkv: '🎬', webm: '🎬', mp3: '🎵', wav: '🎵', flac: '🎵', m4a: '🎵',
  zip: '🗜️', rar: '🗜️', '7z': '🗜️', stl: '🧊', '3mf': '🧊', obj: '🧊',
};

export function FilesCard() {
  const [found, setFound] = useState<Found | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [said, setSaid] = useState('');
  const phone = onPhone();

  useEffect(() => {
    const show = (event: Event) => {
      const data = (event as CustomEvent<Found>).detail;
      if (data?.items?.length) {
        setFound(data);
        setSaid('');
      }
    };
    window.addEventListener('jarvis:files', show);
    return () => window.removeEventListener('jarvis:files', show);
  }, []);

  if (!found?.items?.length) return null;

  const act = async (number: number, show: boolean) => {
    setBusy(number);
    try {
      const result = await api.post<{ ok: boolean; said: string }>('/files/found/open', { number, show });
      setSaid(result.said.replace(/\*\*/g, ''));
    } catch (error) {
      setSaid((error as Error).message || "That didn't work.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="files-card" aria-label="Files found">
      <div className="files-card__head">
        <span className="files-card__title">
          {found.close ? 'Closest matches' : found.items.length === 1 ? 'Found it' : `Found ${found.items.length} files`}
        </span>
        <button className="files-card__close" onClick={() => setFound(null)} aria-label="Close">×</button>
      </div>
      <ol className="files-card__list">
        {found.items.map((file) => (
          <li className="files-card__item" key={file.number}>
            <span className="files-card__num" aria-hidden="true">{ICON[file.kind] ?? '📁'}</span>
            <span style={{ minWidth: 0 }}>
              <div className="files-card__name" title={file.name}>{file.name}</div>
              <div className="files-card__meta" title={file.folder}>{file.folder} · {file.when} · {file.size}</div>
            </span>
            <span className="files-card__buttons">
              <button className="mini-action" disabled={busy !== null} onClick={() => act(file.number, false)}
                      title={phone ? 'Opens it on the PC' : undefined}>
                {phone ? 'Open on PC' : 'Open'}
              </button>
              <button className="mini-action" disabled={busy !== null} onClick={() => act(file.number, true)}
                      title="Show it in its folder">
                Folder
              </button>
            </span>
          </li>
        ))}
      </ol>
      {said && <p className="files-card__said">{said}</p>}
    </section>
  );
}
