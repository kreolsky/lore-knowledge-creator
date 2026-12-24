/** Whether the document has a pipeline configured — gates the per-card "Send to agent" action. */
import { useEffect, useState } from 'react';
import { apiClient } from '../api/client';
import { useAppStore } from '../store/app-store';
import { useTranslation } from '../i18n';

const RETRIES = 5;
const RETRY_DELAY_MS = 1500;

/** Re-checks on every flip of `enabled` to true (the config view just closed).
 * The answer is kept WITH its document, so a references reload cannot drop it. */
export function useHasAgentConfig(documentId: string | null, enabled: boolean): boolean {
  const { t } = useTranslation();
  const [answer, setAnswer] = useState<{ documentId: string; has: boolean } | null>(null);

  useEffect(() => {
    if (!enabled || !documentId) return;
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout>;
    const check = (attempt = 0) => {
      apiClient.get(`/agent-config?document_id=${documentId}`)
        .then((data) => {
          if (!cancelled) setAnswer({ documentId, has: !!data });
        })
        // INVARIANT: a FAILED agent-config load must not be treated as "no agent configured".
        // Why: the catch used to latch hasAgentConfig=false, so a transient failure (backend
        // container restart drops the in-flight request) silently hid the run-pipeline button
        // until the user switched documents (No silent degradation, CLAUDE.md). Retry instead,
        // then say so; only an actual empty response (data falsy) hides the button silently.
        .catch(() => {
          if (cancelled) return;
          if (attempt < RETRIES) retryTimer = setTimeout(() => check(attempt + 1), RETRY_DELAY_MS);
          else useAppStore.getState().showToast(t('failedToLoadAgentConfig'), 'error');
        });
    };
    check();
    return () => { cancelled = true; clearTimeout(retryTimer); };
  }, [documentId, enabled, t]);

  return answer?.documentId === documentId && answer.has;
}
