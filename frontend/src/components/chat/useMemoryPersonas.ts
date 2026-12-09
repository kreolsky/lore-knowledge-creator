/** The project's memory-ON persona ids (`''` = Default) for the Brain marks — read from chat-store, re-read on mount and on `refresh`. */

import { useCallback, useEffect } from 'react';
import { useChatStore } from '../../store/chat-store';

/** Memory-ON persona ids (see loadMemoryPersonas in chat-store) and `refresh` to re-read them, e.g. when the picker opens. */
export function useMemoryPersonas(projectId: string | undefined): { ids: ReadonlySet<string>; refresh: () => void } {
  const ids = useChatStore(s => s.memoryPersonaIds);
  const project = useChatStore(s => s.memoryPersonasProject);
  const load = useChatStore(s => s.loadMemoryPersonas);

  const refresh = useCallback(() => {
    if (projectId) void load(projectId);
  }, [projectId, load]);

  useEffect(refresh, [refresh]);

  return { ids: projectId && project === projectId ? ids : EMPTY, refresh };
}

const EMPTY: ReadonlySet<string> = new Set();
