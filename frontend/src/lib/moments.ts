/**
 * Small animations for things that really happened (components/Moments.tsx): the wake word was heard, a message
 * went out, something was remembered, a timer ended, a job failed. Nothing here guesses: each is started by the
 * event that says so.
 */
export type Moment = 'heard' | 'sent' | 'remembered' | 'timer' | 'failed';

export function moment(kind: Moment): void {
  window.dispatchEvent(new CustomEvent('jarvis:moment', { detail: kind }));
}
