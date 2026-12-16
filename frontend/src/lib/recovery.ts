/**
 * The recovery code (2.1, backend/security/vault.py) as the interface handles it.
 *
 * A code pasted into the chat box isn't sent as a message (chats are kept, and may go to an AI model):
 * the Security screen opens instead, with the code waiting in its Recovery code field. It stays in this
 * page's memory only until that field takes it.
 */
const SHAPE = /(?<![\w-])[0-9A-Za-z]{5}-[0-9A-Za-z]{5}-[0-9A-Za-z]{5}-[0-9A-Za-z]{5}(?![\w-])/;

let waiting = '';

/** The recovery code in this text, if it has one. */
export function recoveryCodeIn(text: string): string {
  const found = SHAPE.exec(text || '');
  return found ? found[0].toUpperCase() : '';
}

export function holdRecoveryCode(code: string): void {
  waiting = code;
}

/** The code pasted into the chat box, once: taken by the Recovery code field. */
export function takeRecoveryCode(): string {
  const code = waiting;
  waiting = '';
  return code;
}
