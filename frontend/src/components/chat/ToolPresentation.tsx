/**
 * A tool chip's body drawn from the tool's own presentation card
 * (`tool/result.meta` with `card: 'lore'`, built by the backend handler — see
 * SYSTEM: tool-presentation). Renders the card's blocks, then the raw result
 * under a collapsed disclosure, byte-identical to the generic chip's body.
 * Reads `documents` from the app store for live titles and the deleted signal.
 */

import { useState } from 'react';
import type { KeyboardEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { useAppStore } from '../../store/app-store';
import { openDocument } from '../../navigation/open-document';
import { useTranslation } from '../../i18n';

export interface PresentationRef { id: string; title: string }
export type PresentationBlock =
  | { type: 'text'; text: string; ref: PresentationRef | null }
  | { type: 'ref'; label: string; ref: PresentationRef | null };
export interface LorePresentation { card: 'lore'; summary: string; blocks: PresentationBlock[] }

/** The meta is a Lore card — a shape check, never a tool-name check. */
export function asLorePresentation(meta: unknown): LorePresentation | null {
  if (typeof meta !== 'object' || meta === null) return null;
  const m = meta as Record<string, unknown>;
  return m.card === 'lore' && typeof m.summary === 'string' && Array.isArray(m.blocks)
    ? m as unknown as LorePresentation : null;
}

const LABEL_KEYS: Record<string, 'toolViewFact' | 'toolViewAnchor'> = {
  fact: 'toolViewFact',
  anchor: 'toolViewAnchor',
};

function onKey(ev: KeyboardEvent<HTMLSpanElement>) {
  if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); ev.currentTarget.click(); }
}

function DocLink({ docRef }: { docRef: PresentationRef }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const doc = useAppStore(s => s.documents.find(d => d.document_id === docRef.id));
  // WHY: absence from `documents` is the one "deleted" signal — openDocument
  // returns silently for such an id, so the row must say so instead.
  if (!doc) {
    return <span className="line-through text-text-dim" title={t('toolViewDocDeleted')}>{docRef.title || docRef.id}</span>;
  }
  return (
    <span
      role="button"
      tabIndex={0}
      title={docRef.id}
      className="text-accent-text cursor-pointer underline-offset-2 hover:underline"
      onClick={() => openDocument(docRef.id, { navigate })}
      onKeyDown={onKey}
    >
      {doc.title || docRef.title}
    </span>
  );
}

function Block({ block }: { block: PresentationBlock }) {
  const { t } = useTranslation();
  if (block.type === 'text') {
    return (
      <div className="flex flex-col gap-0.5">
        {block.ref && <div className="font-medium"><DocLink docRef={block.ref} /></div>}
        <div className="whitespace-pre-wrap break-words">{block.text}</div>
      </div>
    );
  }
  const key = LABEL_KEYS[block.label];
  return (
    <div className="flex items-baseline gap-2 min-w-0">
      <span className="text-text-dim shrink-0">{key ? t(key) : block.label}</span>
      <span className="text-text-dim shrink-0">→</span>
      <span className="truncate min-w-0">
        {block.ref ? <DocLink docRef={block.ref} /> : <span className="text-text-dim">{t('toolViewNoAnchor')}</span>}
      </span>
    </div>
  );
}

export function ToolPresentation({ presentation, raw }: { presentation: LorePresentation; raw: string }) {
  const { t } = useTranslation();
  const [rawOpen, setRawOpen] = useState(false);
  return (
    <div className="flex flex-col gap-2 text-ui-sm">
      {presentation.blocks.map((b, i) => <Block key={i} block={b} />)}
      {raw && (
        <div>
          <span
            role="button"
            tabIndex={0}
            aria-expanded={rawOpen}
            className="inline-flex items-center gap-1 text-text-dim cursor-pointer hover:text-text"
            onClick={() => setRawOpen(o => !o)}
            onKeyDown={onKey}
          >
            {rawOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
            {t('toolViewRawResult')}
          </span>
          {rawOpen && <pre className="text-xs font-mono whitespace-pre-wrap break-words m-0 mt-1">{raw}</pre>}
        </div>
      )}
    </div>
  );
}
