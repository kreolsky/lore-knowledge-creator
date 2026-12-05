/** Pure derived-state hooks and lookups for the chat composer and list — useMemo/plain computations over their inputs, no effects. */
import { useMemo } from 'react';

import type { Document } from '../../types';
import { totalAttachmentBytes } from '../../utils/attachment-size';

/**
 * Personas ≡ system prompts:
 * a persona is any DIRECT child document of the Personas folder (the reserved doc
 * whose system_role === 'system_prompt'), identified by parent_id — NOT by a role
 * tag. Plain docs (no is_system/role) added there are selectable personas.
 */
export function useSystemPrompts(documents: Document[]): { systemPrompts: Document[] } {
  const personasFolderId = useMemo(
    () => documents.find(d => d.system_role === 'system_prompt')?.document_id ?? null,
    [documents],
  );
  const systemPrompts = useMemo(
    () => personasFolderId
      ? documents.filter(d => d.parent_id === personasFolderId)
      : [],
    [documents, personasFolderId],
  );
  return { systemPrompts };
}

/** The title of persona `id` (any document in the tree); null for Default or an unknown id. */
export function personaTitle(documents: Document[], id: string | null | undefined): string | null {
  return id ? documents.find(d => d.document_id === id)?.title ?? null : null;
}

/**
 * Shared attachment-budget math over the turn's PRESSED images. Only the new turn
 * counts: the wire carries the tail turn's images alone (see the INVARIANT in
 * completionBody).
 */
export function useAttachmentBudget(
  maxAttachmentMb: number,
  images: string[],
): {
  projectedAttachmentBytes: number;
  attachmentsOverLimit: boolean;
} {
  const projectedAttachmentBytes = totalAttachmentBytes(images);
  return {
    projectedAttachmentBytes,
    attachmentsOverLimit: projectedAttachmentBytes > maxAttachmentMb * 1024 * 1024,
  };
}
