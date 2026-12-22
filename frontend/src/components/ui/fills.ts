/**
 * Button fills — the ONLY home of a colored button look (Button variants, IconButton filled/pressed).
 * INVARIANT: ui/Button.tsx and ui/IconButton.tsx draw a colored background only through a constant here.
 * Why: hand-mixed tints in the button tables (bg-accent/15, a `bg-accent!` override) drifted from the
 * Send button's accent more than once; frontend/eslint.config.js (NO_FILL_OUTSIDE_FILLS) holds the line.
 */

/** Button `primary`, IconButton `filled color="accent"` and the accent ON state of a pressed toggle. */
export const accentFill = 'bg-accent text-white hover:brightness-108';

/** Button `danger`, IconButton `filled color="red"` — the voice-recording red (--red-fill, see .mic-recording). */
export const dangerFill = 'bg-[var(--red-fill)] text-white hover:brightness-108';

/** Button `highlight`. */
export const highlightFill = 'bg-[var(--color-highlight-agent)] text-white hover:brightness-108';

/** IconButton `pressed color="green"` — a tint, not a fill (privacy mode ON). */
export const greenTint = 'bg-green/15 text-green hover:bg-green/25 hover:text-green';
