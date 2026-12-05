/** The project's memory-ON persona ids (`''` = Default) for the Brain marks — read from chat-store, loaded once per project and persona set. */

import { useEffect } from 'react';
import { useChatStore } from '../../store/chat-store';
import type { Document } from '../../types';

/** Ids of `personas` with conversation memory ON (see loadMemoryPersonas in chat-store). */
export function useMemoryPersonas(projectId: string | undefined, personas: Document[]): ReadonlySet<string> {
  const ids = useChatStore(s => s.memoryPersonaIds);
  const project = useChatStore(s => s.memoryPersonasProject);
  const load = useChatStore(s => s.loadMemoryPersonas);
  const key = personas.map(p => `${p.document_id}@${p.updated_at}`).join(',');

  useEffect(() => {
    if (projectId) void load(projectId, key);
  }, [projectId, key, load]);

  return projectId && project === projectId ? ids : EMPTY;
}

const EMPTY: ReadonlySet<string> = new Set();
