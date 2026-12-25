/**
 * useAccessTabState — derives the collapsed-tab tint for the Access tab.
 *
 * SYSTEM: access-panel — the tint reflects the STRONGEST active access on the
 * current document, top→down:
 *   red    — an agent key with auto_apply (read-write agent) lives on this doc
 *   yellow — an active anonymous share OR the project carries any audience row
 *   blue   — a widget-only key lives on this doc
 *   none   — no external access
 *
 * ARCH: human members do NOT drive
 * the color (decided) — only the external/anonymous surface does. The tint is
 * cosmetic; access is still enforced server-side. Re-fetches on doc/project
 * change; tolerates load failure by falling back to 'none' (no silent
 * degradation in the panel itself — the panel surfaces its own errors).
 */
import { useEffect, useState } from 'react';
import { apiClient } from '../api/client';
import { listShares } from '../api/public-share';
import { useEvent } from './useEvent';

export type AccessTabTint = 'none' | 'blue' | 'yellow' | 'red';

interface ApiKeyRow {
  capabilities?: string[];
  auto_apply?: boolean | null;
}

export function useAccessTabState(
  docId: string | null | undefined,
  projectId: string | null | undefined,
  hasAudience: boolean,
): AccessTabTint {
  const [tint, setTint] = useState<AccessTabTint>('none');
  // A share minted/revoke elsewhere (artifact toolbar Publish, Access panel)
  // must recolor the tab here too — bump a revision into the fetch deps.
  const [sharesRev, setSharesRev] = useState(0);
  useEvent('shares:changed', () => { setSharesRev(r => r + 1); });

  useEffect(() => {
    if (!docId || !projectId) { setTint('none'); return; }
    let cancelled = false;
    (async () => {
      try {
        const [keysResp, shares] = await Promise.all([
          apiClient.get(`/api-keys?document_id=${docId}`).catch(() => ({ keys: [] })),
          listShares(projectId, docId).catch(() => ({ shares: [], inherited_from: null, expired_on: null })),
        ]);
        if (cancelled) return;
        const keys: ApiKeyRow[] = (keysResp?.keys ?? []) as ApiKeyRow[];
        const hasAgentFull = keys.some(
          (k) => Array.isArray(k.capabilities) && k.capabilities.includes('agent') && k.auto_apply === true,
        );
        const hasWidget = keys.some(
          (k) => Array.isArray(k.capabilities) && k.capabilities.includes('widget'),
        );
        const hasShare = shares.shares.length > 0;
        // Precedence: red > yellow > blue > none.
        const next: AccessTabTint = hasAgentFull
          ? 'red'
          : (hasShare || hasAudience)
            ? 'yellow'
            : hasWidget
              ? 'blue'
              : 'none';
        setTint(next);
      } catch {
        if (!cancelled) setTint('none');
      }
    })();
    return () => { cancelled = true; };
  }, [docId, projectId, hasAudience, sharesRev]);

  return tint;
}
