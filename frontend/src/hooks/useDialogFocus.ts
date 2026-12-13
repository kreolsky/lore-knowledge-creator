/** Dialog keyboard contract shared by Modal and the image lightbox: focus on open, focus restore on close, Escape, Tab trap. */
import { useEffect, type RefObject } from 'react';

const FOCUSABLE = 'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])';

/**
 * While `open`, focuses `focusRef` (else the first text field, else the first
 * focusable) inside `dialogRef`, and restores the previously focused element on
 * close. Returns the keydown handler for the dialog's overlay: Escape → onClose,
 * Tab / Shift+Tab cycle inside the dialog.
 */
export function useDialogFocus(
  open: boolean,
  dialogRef: RefObject<HTMLElement | null>,
  onClose: () => void,
  focusRef?: RefObject<HTMLElement | null>,
): (e: React.KeyboardEvent) => void {
  useEffect(() => {
    if (!open) return;
    const previousFocus = document.activeElement;
    const dialog = dialogRef.current;
    const focusTarget = focusRef?.current
      ?? dialog?.querySelector<HTMLElement>('textarea:not([disabled]),input:not([disabled])');
    if (focusTarget) {
      focusTarget.focus();
    } else {
      const first = dialog?.querySelector<HTMLElement>(FOCUSABLE);
      first?.focus();
    }
    return () => {
      (previousFocus as HTMLElement)?.focus?.();
    };
    // WHY: dialogRef/focusRef are intentionally excluded: a stable ref's .current updates without
    // re-running this effect; the dialog re-mounts via the `open` toggle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  return (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { onClose(); return; }
    if (e.key !== 'Tab') return;
    const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
    if (focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
}
