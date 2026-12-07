/**
 * ARCH: Modal's 14px corners (rounded-modal) are one of two radius exceptions (buttons: rounded-btn),
 * intentional exception to the project-wide border-radius:0 rule.
 */
import { useId, useRef, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { IconButton } from './IconButton';
import { useDialogFocus } from '../../hooks/useDialogFocus';

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  width?: number;
  children: React.ReactNode;
  footer?: React.ReactNode;
  /** Accessible label for the close button. Pass t('close') from consumer. */
  closeLabel?: string;
  /**
   * Element to focus on open instead of the first focusable child. Why: by
   * default the first focusable is the header close (X) button; pass a ref to a
   * primary action so Enter confirms the intended (non-destructive) action.
   */
  focusRef?: RefObject<HTMLElement | null>;
}

export function Modal({ open, onClose, title, width = 420, children, footer, closeLabel = 'Close', focusRef }: ModalProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();

  const handleKeyDown = useDialogFocus(open, dialogRef, onClose, focusRef);

  if (!open) return null;

  return createPortal(
    <div
      className="fixed inset-0 bg-black/35 z-[200] flex items-center justify-center"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      onKeyDown={handleKeyDown}
    >
      {/* WHY: tabIndex -1 — a click on a non-focusable part of the dialog (its frame,
          an image) lands focus here instead of on <body>, which sits outside the
          overlay's onKeyDown, so Escape and the Tab trap keep working. */}
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="bg-surface border border-border rounded-modal max-w-[calc(100vw-32px)] shadow-[0_24px_64px_rgba(0,0,0,0.3)] flex flex-col overflow-hidden outline-none"
        style={{ width }}
      >
        <div className="flex items-center py-4 px-5 gap-2">
          <span id={titleId} className="text-sm font-semibold text-text flex-1">{title}</span>
          <IconButton onClick={onClose} aria-label={closeLabel}><X size={15} /></IconButton>
        </div>
        <div className="px-5 pb-5 flex flex-col gap-4">
          {children}
        </div>
        {footer && (
          <div className="py-3 px-5 border-t border-border-soft flex justify-end gap-2">
            {footer}
          </div>
        )}
      </div>
    </div>,
    document.body
  );
}
