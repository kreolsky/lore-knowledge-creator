/**
 * Tiered sorting for document picker search results.
 *
 * Sort key priority: Name Match → Proximity (tree distance) → Recency.
 * // SYSTEM: document-sort — picker result ranking
 */

import type { Document, Reference } from '../types';
import { buildParentMap, childrenMap, descendantIds } from './document-hierarchy';

// ARCH: Project itself is a virtual root above all documents — disconnected
// subtrees still have a finite distance via the project node.
// EXPORTED: the chat-session proximity
// comparator reuses the same root sentinel + tree-walk as the picker sort, so a
// doc-less chat session ranks by PROJECT_ROOT distance (finite) instead of being
// a special case. Keep behavior unchanged — only the export surface widened.
export const PROJECT_ROOT = '\0__project__';

export function treeDistance(
  docA: string,
  docB: string,
  parentMap: Map<string, string | null>,
): number {
  if (docA === docB) return 0;

  const depthsB = new Map<string, number>();
  let cur: string | null = docB;
  let d = 0;
  while (cur) {
    depthsB.set(cur, d++);
    cur = parentMap.get(cur) ?? null;
  }
  depthsB.set(PROJECT_ROOT, d);

  cur = docA;
  d = 0;
  while (cur) {
    const db = depthsB.get(cur);
    if (db !== undefined) return d + db;
    cur = parentMap.get(cur) ?? null;
    d++;
  }
  return d + (depthsB.get(PROJECT_ROOT) ?? 0);
}

type NameMatchTier = 0 | 1 | 2;

function nameMatchTier(title: string, query: string): NameMatchTier {
  const t = title.toLowerCase();
  const q = query.toLowerCase();
  if (t === q) return 0;
  if (t.startsWith(q)) return 1;
  return 2;
}

// ARCH: the chat list-hide set — the
// union of subtree(F) over every document F flagged `chats_unindexed` while the
// OPEN document is outside it ("inside" = F is the open doc or one of its
// ancestors). A CLIENT mirror of the backend recall rule (hidden_doc_ids in
// chat_sessions/recall_search.py): read-time and viewer-relative, never
// denormalized onto chats, so a subtree move changes the list with no writes.
// No open document (project root view) ⇒ outside every F. The walk has NO depth
// cap (a cap fails OPEN — chats below it would leak into the list) and stops on
// revisit, so a cyclic parent_id still terminates.
// INVARIANT: pure over the same flat `documents` rows the tree and the Access
// tab read. Why: one input set means the chat list, SearchPanel title hits and
// the EyeOff mark can never disagree about who is flagged.
export function listHiddenDocIds(documents: Document[], currentDocId: string | null): Set<string> {
  const flagged = documents.filter(d => d.chats_unindexed).map(d => d.document_id);
  if (flagged.length === 0) return new Set();

  const parentMap = buildParentMap(documents);

  const inside = new Set<string>();
  if (currentDocId) {
    let cur: string | null = currentDocId;
    while (cur && !inside.has(cur)) {
      inside.add(cur);
      cur = parentMap.get(cur) ?? null;
    }
  }

  const outside = flagged.filter(root => !inside.has(root));
  return descendantIds(outside, childrenMap(parentMap), { includeRoots: true });
}

export function sortReferences(refs: Reference[], query: string): Reference[] {
  return [...refs].sort((a, b) => {
    const tierA = nameMatchTier(a.title, query);
    const tierB = nameMatchTier(b.title, query);
    if (tierA !== tierB) return tierA - tierB;
    return new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
  });
}

// INVARIANT: picker tiebreaker mirrors the right-panel tree order (sort_key ASC, then
// document_id) — same comparator as `sortSiblings` in app-store.ts.
// Why: pickers must present siblings in the order the user deliberately arranged via
// drag-reorder, not alphabetically or by recency.
function compareBySortKey(a: Document, b: Document): number {
  const ka = a.sort_key ?? '';
  const kb = b.sort_key ?? '';
  if (ka !== kb) return ka < kb ? -1 : 1;
  return a.document_id < b.document_id ? -1 : a.document_id > b.document_id ? 1 : 0;
}

// ARCH: Chat picker sort — anchor doc → tree distance → descendants-first → name-match → sort_key (tree order).
// Name-match preserves search relevance within proximity tiers; the final tiebreaker mirrors
// the right-panel tree order (sort_key) so ties surface in the user's arranged order.
export function sortDocumentsForChat(
  docs: Document[],
  anchorDocId: string | null,
  parentMap: Map<string, string | null>,
  query: string = '',
): Document[] {
  if (!anchorDocId) {
    return [...docs].sort((a, b) => {
      const tierA = nameMatchTier(a.title, query);
      const tierB = nameMatchTier(b.title, query);
      if (tierA !== tierB) return tierA - tierB;
      return compareBySortKey(a, b);
    });
  }
  const descendants = descendantIds([anchorDocId], childrenMap(parentMap), { includeRoots: true });
  return [...docs].sort((a, b) => {
    const selfA = a.document_id === anchorDocId ? 0 : 1;
    const selfB = b.document_id === anchorDocId ? 0 : 1;
    if (selfA !== selfB) return selfA - selfB;

    const distA = treeDistance(anchorDocId, a.document_id, parentMap);
    const distB = treeDistance(anchorDocId, b.document_id, parentMap);
    if (distA !== distB) return distA - distB;

    const kinA = descendants.has(a.document_id) ? 0 : 1;
    const kinB = descendants.has(b.document_id) ? 0 : 1;
    if (kinA !== kinB) return kinA - kinB;

    const tierA = nameMatchTier(a.title, query);
    const tierB = nameMatchTier(b.title, query);
    if (tierA !== tierB) return tierA - tierB;

    return compareBySortKey(a, b);
  });
}
