/** Agent-step image thumbnail + shared full-image lightbox, split out of
 * MessageBubble.tsx (behavior-preserving). */

import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, Download, Trash2, X } from 'lucide-react';
import { IconButton } from '../../../ui';
import { useDialogFocus } from '../../../../hooks/useDialogFocus';
import { useArmedAction } from '../../../../hooks/useArmedAction';
import { useTranslation } from '../../../../i18n';
import { useOutsideDrag } from '../../../../hooks/useOutsideDrag';
import { referenceFileUrl } from '../../../../utils/reference-url';

/**
 * The thumbnail of an image-bearing agent-step chip — the generate_image plate
 * and the view_chat_image plate share it, so both chips look and behave alike.
 * Click → invokes onOpen (the parent opens the SHARED lightbox, rendered
 * OUTSIDE the plate: a click inside the plate body collapses the plate). A
 * failed thumbnail fetch surfaces an explicit error placeholder (no-silent-
 * degradation — reuses the image-error pattern from the message bubble).
 *
 * The thumbnail IS the clickable surface (an image-wrapping button). The closed-
 * prop Button/IconButton cannot express this layout, matching the ToolPlate
 * disclosure-header precedent.
 *
 * With `dragRefId` (a stored reference), dragged past the threshold onto an
 * editable editor it inserts the image's `ref:` embed at the drop point
 * (useOutsideDrag); a plain click still opens the lightbox.
 */
export function ImageThumb({ src, label, alt, onOpen, dragRefId }: {
  src: string;
  label: string;
  alt: string;
  onOpen: () => void;
  dragRefId?: string;
}) {
  const { t } = useTranslation();
  const [loaded, setLoaded] = useState(false);
  const [errored, setErrored] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  useOutsideDrag(buttonRef, dragRefId ?? '', dragRefId !== undefined && !errored);

  if (errored) {
    return (
      <div className="text-xs text-red flex items-center gap-1">
        <AlertTriangle size={12} />
        {t('failedToLoadImages')}
      </div>
    );
  }

  return (
    // eslint-disable-next-line react/forbid-elements
    <button
      ref={buttonRef}
      type="button"
      onClick={onOpen}
      onDragStart={(e) => e.preventDefault()}
      aria-label={label}
      title={label}
      className="block border border-border cursor-pointer hover:opacity-80 transition-opacity"
    >
      {!loaded && (
        <div className="w-[180px] h-[135px] bg-surface2 animate-pulse" />
      )}
      <img
        src={src}
        alt={alt}
        onLoad={() => setLoaded(true)}
        onError={() => setErrored(true)}
        className={`max-w-[180px] max-h-[180px] object-contain ${loaded ? 'block' : 'hidden'}`}
      />
    </button>
  );
}

/**
 * The full-image file URL of a generated image. The file route resolves by
 * reference_id and uses the basename ONLY as the Content-Disposition download name
 * (which outranks the link's `download` attribute), so the basename is the name a
 * download gets: `{document title}-{n}.png`, or `image-{n}.png` with no title.
 */
export function generatedImageUrl(imageRefId: string, title: string, n: number): string {
  // Path- and filesystem-hostile characters go; encodeURIComponent keeps
  // spaces and non-ASCII titles intact through the path segment.
  const stem = title.replace(/[\\/?#%:*"<>|]/g, '_').trim() || 'image';
  return referenceFileUrl(imageRefId, encodeURIComponent(`${stem}-${n}.png`));
}

/** Download filename for a lightbox src: a URL already names its file (the
 * basename — generatedImageUrl); a data-URI attachment is numbered by position,
 * its extension taken from the mime. */
function downloadName(src: string, n: number): string {
  if (!src.startsWith('data:')) return decodeURIComponent(src.split('/').pop() ?? '');
  const ext = src.slice('data:image/'.length, src.indexOf(';')).replace('jpeg', 'jpg');
  return `image-${n}.${ext || 'png'}`;
}

/**
 * The full image, keyed by `src` (see ImageLightbox) so navigating remounts it
 * with a fresh naturalWidth. `src` is a pre-built URL: generated-image callers
 * pass referenceFileUrl(id, 'full.png'); user-attachment callers pass the data
 * URI directly. `maxClass` bounds it to the stage left by the overlay's chrome.
 */
function LightboxImage({ src, actualSize, maxClass, onError }: {
  src: string; actualSize?: boolean; maxClass: string; onError: () => void;
}) {
  const { t } = useTranslation();
  const [naturalWidth, setNaturalWidth] = useState<number | null>(null);
  if (actualSize) {
    // WHY: width in CSS pixels = image pixels / devicePixelRatio, so one image
    // pixel lands on one device pixel; a larger image scrolls, it never scales.
    return (
      <div data-lightbox-content className={`overflow-auto ${maxClass}`}>
        <img
          src={src}
          alt={t('generatedImage')}
          onLoad={e => setNaturalWidth(e.currentTarget.naturalWidth)}
          onError={onError}
          className="block max-w-none"
          style={naturalWidth ? { width: naturalWidth / window.devicePixelRatio } : undefined}
        />
      </div>
    );
  }
  return (
    <img
      src={src}
      alt={t('generatedImage')}
      onError={onError}
      className={`block object-contain shadow-[0_24px_64px_rgba(0,0,0,0.25)] ${maxClass}`}
    />
  );
}

/** Milliseconds without pointer or key activity before the overlay chrome fades. */
const CHROME_IDLE_MS = 2000;

/** Horizontal travel (px) that turns a touch drag into a swipe to the next/previous image. */
const SWIPE_MIN_PX = 50;

/**
 * The shared full-image viewer for one image set (N images): a full-viewport
 * overlay in the page's own colour (no window frame), the image fitted to the
 * viewport. Chrome floats over it — trash, download and close top-right; a thumbnail strip at the bottom — and
 * fades after CHROME_IDLE_MS without pointer/key activity (always shown on touch
 * devices and while it holds focus). Clicking the backdrop closes.
 *
 * Keyboard: ←/→ cycle with wrap-around; Escape closes and Tab stays inside the
 * overlay (useDialogFocus — the same contract as Modal); focus returns to the
 * opener on close. Navigation and strip are HIDDEN for single-image sets.
 *
 * ARCH: src-based, not reference-ID-based.
 * Generated-image callers build the URL list from reference IDs (referenceFileUrl);
 * user-attachment callers pass the data URIs directly. This is the ONLY component
 * for full-image viewing, so the two windows are guaranteed byte-identical.
 *
 * The nav zones are two invisible, aria-labeled <button> overlays sized to the image's side
 * thirds — screen-reader nav, a focusable Tab target and a click target, without
 * splitting the image. The document-level keydown listener is registered only
 * while this component is mounted (openIndex !== null in the parent), so exactly
 * one listener exists at a time.
 *
 * `onDelete(i)` (optional, generated-image callers only) adds the armed trash to
 * the top bar and the `Delete` key (press twice; Backspace is the same key on
 * macOS keyboards). One armed state serves both, so a keyed delete cannot fire on
 * a half-armed click. A broken image keeps the trash (the reference row exists
 * while only its file failed to load) but offers no download.
 *
 * `actualSize` shows 1 image pixel = 1 device pixel in a scrollable frame: the
 * person judges small-text legibility on the bytes the model gets. The nav zones
 * narrow to the edges there, so the wheel reaches the frame between them.
 *
 * Narrow screens (< sm): the image fills the viewport width, the strip and the
 * nav zones are hidden, a horizontal swipe navigates and an "n / N" counter
 * in the top bar stands in for the strip.
 */
export function ImageLightbox({
  srcs,
  index,
  onIndexChange,
  onClose,
  title,
  onDelete,
  actualSize,
}: {
  srcs: string[];
  index: number;
  onIndexChange: (i: number) => void;
  onClose: () => void;
  title: string;
  onDelete?: (i: number) => void;
  actualSize?: boolean;
}) {
  const { t } = useTranslation();
  const dialogRef = useRef<HTMLDivElement>(null);
  const handleDialogKeys = useDialogFocus(true, dialogRef, onClose);
  const zoneWidth = actualSize ? 'w-12' : 'w-1/3';
  const current = srcs[index];
  const multi = srcs.length > 1;
  // WHY: the error is tracked per src, so a broken image never taints the next one.
  const [erroredSrc, setErroredSrc] = useState<string | null>(null);
  const errored = erroredSrc === current;
  const deleteAction = useArmedAction();
  const [chromeVisible, setChromeVisible] = useState(true);
  const idleTimer = useRef<number | undefined>(undefined);
  const wake = useCallback(() => {
    setChromeVisible(true);
    window.clearTimeout(idleTimer.current);
    idleTimer.current = window.setTimeout(() => setChromeVisible(false), CHROME_IDLE_MS);
  }, []);
  useEffect(() => {
    wake();
    return () => window.clearTimeout(idleTimer.current);
  }, [wake]);
  // Single source of each wrap-around direction — reused by both the keydown
  // handler and the nav-zone onClicks so keyboard and mouse nav cannot diverge.
  const goNext = () => onIndexChange((index + 1) % srcs.length);
  const goPrev = () => onIndexChange((index - 1 + srcs.length) % srcs.length);
  const touchStartX = useRef<number | null>(null);
  const onTouchStart = (e: React.TouchEvent) => {
    touchStartX.current = e.touches.length === 1 ? e.touches[0].clientX : null;
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touchStartX.current;
    touchStartX.current = null;
    if (!multi || start === null || actualSize) return;
    const dx = e.changedTouches[0].clientX - start;
    if (Math.abs(dx) < SWIPE_MIN_PX) return;
    if (dx < 0) goNext(); else goPrev();
  };
  const requestDelete = () => {
    if (onDelete) deleteAction.handleClick(() => onDelete(index));
  };
  // Destructured: `deleteAction` itself is a fresh object every render, while
  // `disarm` is a stable useCallback — the effect deps want the stable ref.
  const { disarm: disarmDelete } = deleteAction;

  // Navigating away disarms a half-armed delete — the armed state belongs to
  // the image it was pressed on (mouse-leave parity for the keyboard path:
  // arm on A, flip to B, and the next Delete press must ARM, not fire).
  useEffect(() => { disarmDelete(); }, [index, disarmDelete]);

  // Document-scoped arrow navigation (wrap-around). Mounted only while open, so
  // only one such listener ever exists. Re-subscribes on index change so the
  // closure always holds the latest index.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      wake();
      if (e.key === 'ArrowRight') {
        e.preventDefault();
        goNext();
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        goPrev();
      } else if (onDelete && (e.key === 'Delete' || e.key === 'Backspace')) {
        e.preventDefault();
        requestDelete();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
    // WHY: goNext/goPrev/requestDelete are re-created every render and close over
    // index + srcs.length + onDelete — re-subscribe on those, not on each render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, srcs.length, onDelete, wake]);

  // A click on anything but the image, a control or the error placeholder is a backdrop click.
  const closeOnBackdrop = (e: React.MouseEvent) => {
    if (!(e.target as HTMLElement).closest('img,button,a,[data-lightbox-content]')) onClose();
  };
  const chromeClass = `transition-opacity duration-200 ${chromeVisible ? 'opacity-100' : 'opacity-0'} focus-within:opacity-100 [@media(hover:none)]:opacity-100`;
  // The stage is the viewport minus the top bar (56px), the side gutters (64px
  // each) and, for a gallery, the thumbnail strip (80px). Narrow screens drop
  // the gutters and the strip.
  const maxClass = multi
    ? 'max-w-[calc(100vw-128px)] max-h-[calc(100vh-152px)] max-sm:max-w-[100vw] max-sm:max-h-[calc(100vh-88px)]'
    : 'max-w-[calc(100vw-128px)] max-h-[calc(100vh-88px)] max-sm:max-w-[100vw]';

  return createPortal(
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      tabIndex={-1}
      className="fixed inset-0 z-[200] flex flex-col bg-bg/90 backdrop-blur-sm outline-none"
      onKeyDown={handleDialogKeys}
      onMouseMove={wake}
      onClick={closeOnBackdrop}
    >
      {/* Top bar first in DOM order, so the close button takes focus on open. */}
      <div className={`flex items-center gap-1 h-14 px-4 shrink-0 ${chromeClass}`}>
        <span className="flex-1 text-xs text-text-dim">
          {multi && <span className="sm:hidden">{t('imageCounter', { n: index + 1, total: srcs.length })}</span>}
        </span>
        {onDelete && (
          <IconButton
            size="md"
            danger
            filled={deleteAction.armed}
            title={t('deleteImage')}
            aria-label={t('deleteImage')}
            onClick={requestDelete}
            onMouseLeave={deleteAction.disarm}
          >
            <Trash2 size={16} />
          </IconButton>
        )}
        {!errored && (
          <IconButton
            size="md"
            href={current}
            download={downloadName(current, index + 1)}
            title={t('download')}
            aria-label={t('download')}
          >
            <Download size={16} />
          </IconButton>
        )}
        <IconButton size="md" onClick={onClose} title={t('close')} aria-label={t('close')}>
          <X size={16} />
        </IconButton>
      </div>

      <div
        className="flex-1 min-h-0 flex items-center justify-center px-16 max-sm:px-0"
        onTouchStart={onTouchStart}
        onTouchEnd={onTouchEnd}
      >
        {/* relative wrapper so the nav zones overlay the image thirds. */}
        <div className="relative">
          {errored ? (
            <div data-lightbox-content className="text-xs text-red flex items-center gap-1 justify-center min-h-[200px] min-w-[280px] px-4 text-center bg-surface border border-border">
              <AlertTriangle size={12} />
              {t('failedToLoadImages')}
            </div>
          ) : (
            <LightboxImage
              key={current}
              src={current}
              actualSize={actualSize}
              maxClass={maxClass}
              onError={() => setErroredSrc(current)}
            />
          )}
          {multi && (
            <>
              {/* eslint-disable-next-line react/forbid-elements */}
              <button
                type="button"
                aria-label={t('previousImage')}
                title={t('previousImage')}
                onClick={goPrev}
                className={`absolute inset-y-0 left-0 ${zoneWidth} cursor-pointer bg-transparent max-sm:hidden`}
              />
              {/* eslint-disable-next-line react/forbid-elements */}
              <button
                type="button"
                aria-label={t('nextImage')}
                title={t('nextImage')}
                onClick={goNext}
                className={`absolute inset-y-0 right-0 ${zoneWidth} cursor-pointer bg-transparent max-sm:hidden`}
              />
            </>
          )}
        </div>
      </div>

      {multi ? (
        <div className={`flex items-center justify-center gap-2 h-16 mb-4 px-16 shrink-0 overflow-x-auto max-sm:hidden ${chromeClass}`}>
          {srcs.map((src, i) => (
            // eslint-disable-next-line react/forbid-elements
            <button
              key={`${i}-${src.slice(0, 64)}`}
              type="button"
              onClick={() => onIndexChange(i)}
              aria-label={t('imageCounter', { n: i + 1, total: srcs.length })}
              aria-current={i === index}
              className={`shrink-0 h-14 overflow-hidden rounded-select border-(length:--select-edge) cursor-pointer transition-opacity ${i === index ? 'border-accent opacity-100' : 'border-transparent opacity-60 hover:opacity-100'}`}
            >
              <img src={src} alt="" className="block h-full w-auto max-w-[96px] object-cover" />
            </button>
          ))}
        </div>
      ) : (
        <div className="h-8 shrink-0" />
      )}
    </div>,
    document.body,
  );
}
