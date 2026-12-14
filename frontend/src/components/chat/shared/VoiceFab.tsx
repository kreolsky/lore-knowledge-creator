/** Floating round mic of the compact composer — tap toggles the take, a drag moves it (position remembered); while recording, live level bars run around it. */
// see SYSTEM: chat-composer — the compact (phone) voice-first layout.

import { useEffect, useRef, useState } from 'react';
import { Loader2, Mic, Square } from 'lucide-react';
import { IconButton } from '../../ui';
import { useTranslation } from '../../../i18n';

const STORAGE_KEY = 'lore.voiceFabOffset';
// WHY a threshold: a finger never lands still — under it the press is a tap, over it a drag.
const DRAG_THRESHOLD_PX = 6;

const RING_BARS = 32;
// Bars start just outside the 56px button (radius 28) and grow outward up to RING_MAX_PX.
const RING_RADIUS_PX = 32;
const RING_MAX_PX = 14;

interface Offset { x: number; y: number }

/** Drive the ring's bars from the mic stream: one analyser bin per bar, mirrored so the ring is symmetric. */
function useLevelRing(stream: MediaStream | null, ringRef: React.RefObject<HTMLDivElement | null>) {
  useEffect(() => {
    if (!stream) return;
    const ctx = new AudioContext();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 64;
    ctx.createMediaStreamSource(stream).connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);
    let frame = 0;
    // WHY direct style writes, not state: 60 re-renders a second for a level meter
    // would thrash the composer; the bars are leaf divs nobody else reads.
    const draw = () => {
      analyser.getByteFrequencyData(data);
      const bars = ringRef.current?.children;
      if (bars) {
        const half = bars.length / 2;
        for (let i = 0; i < bars.length; i++) {
          const bin = 1 + (i < half ? i : bars.length - 1 - i);
          const v = data[Math.min(bin, data.length - 1)] / 255;
          const angle = (360 / bars.length) * i;
          (bars[i] as HTMLElement).style.transform =
            `rotate(${angle}deg) translateY(-${RING_RADIUS_PX}px) scaleY(${Math.max(0.15, v)})`;
        }
      }
      frame = requestAnimationFrame(draw);
    };
    draw();
    return () => {
      cancelAnimationFrame(frame);
      void ctx.close();
    };
  }, [stream, ringRef]);
}

function readOffset(): Offset {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) as Offset : null;
    return parsed && Number.isFinite(parsed.x) && Number.isFinite(parsed.y) ? parsed : { x: 0, y: 0 };
  } catch {
    // WHY silent: a corrupt saved position only resets the button to its home spot.
    return { x: 0, y: 0 };
  }
}

interface Props {
  recording: boolean;
  transcribing: boolean;
  /** The live mic stream while recording — drives the level ring. */
  stream: MediaStream | null;
  onToggle: () => void;
}

export function VoiceFab({ recording, transcribing, stream, onToggle }: Props) {
  const { t } = useTranslation();
  const ringRef = useRef<HTMLDivElement>(null);
  useLevelRing(recording ? stream : null, ringRef);
  const [offset, setOffset] = useState<Offset>(readOffset);
  const drag = useRef<{ startX: number; startY: number; base: Offset; moved: boolean } | null>(null);
  const suppressClick = useRef(false);

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    drag.current = { startX: e.clientX, startY: e.clientY, base: offset, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.startX;
    const dy = e.clientY - d.startY;
    if (!d.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return;
    d.moved = true;
    // Clamp so the button stays on screen (half a button of slack at each edge).
    const rect = e.currentTarget.getBoundingClientRect();
    const half = rect.width / 2;
    const homeX = rect.left + half - offset.x;
    const homeY = rect.top + half - offset.y;
    const x = Math.min(Math.max(d.base.x + dx, half - homeX), window.innerWidth - half - homeX);
    const y = Math.min(Math.max(d.base.y + dy, half - homeY), window.innerHeight - half - homeY);
    setOffset({ x, y });
  };
  const onPointerUp = () => {
    const d = drag.current;
    drag.current = null;
    if (!d?.moved) return;
    suppressClick.current = true;
    localStorage.setItem(STORAGE_KEY, JSON.stringify(offset));
  };
  const onClick = () => {
    if (suppressClick.current) { suppressClick.current = false; return; }
    onToggle();
  };

  return (
    <div
      className="voice-fab pointer-events-auto"
      style={{ transform: `translate(${offset.x}px, ${offset.y}px)` }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
    >
      {recording && (
        <div ref={ringRef} className="voice-fab-ring" aria-hidden>
          {Array.from({ length: RING_BARS }, (_, i) => (
            <div key={i} className="voice-fab-bar" style={{ height: RING_MAX_PX, marginTop: -RING_MAX_PX }} />
          ))}
        </div>
      )}
      <IconButton
        filled
        color={recording ? 'red' : 'accent'}
        onClick={onClick}
        disabled={transcribing}
        title={recording ? t('stopRecording') : transcribing ? t('transcribing') : t('voiceInput')}
        aria-label={recording ? t('stopRecording') : t('voiceInput')}
      >
        {transcribing ? <Loader2 size={24} className="animate-spin" /> : recording ? <Square size={20} /> : <Mic size={24} />}
      </IconButton>
    </div>
  );
}
