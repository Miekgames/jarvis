/**
 * "Open this panel at this item" -- for the palette's search results.
 *
 * The palette opens a panel with setPanel, but the panel mounts afterwards, so
 * the item to show is left here and the panel takes it when it mounts. Only
 * a panel that can show one item reads it; for the others, opening the panel
 * is the whole action.
 */
let pending: { panel: string; id: string } | null = null;

export function requestFocus(panel: string, id: string): void {
  pending = { panel, id };
}

/** The item a panel was opened for, once: reading it clears it. */
export function takeFocus(panel: string): string | null {
  if (!pending || pending.panel !== panel) return null;
  const { id } = pending;
  pending = null;
  return id;
}
