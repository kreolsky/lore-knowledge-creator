/** Admin embeddings tab — doc + chat-index coverage bullets, embed-now, index-chats. */

import { useEffect, useState, useCallback } from 'react';
import { Button, CenterHeading } from '../ui';
import { apiClient } from '../../api/client';
import { useAppStore } from '../../store/app-store';
import { useTranslation } from '../../i18n';

interface EmbeddingStats {
  doc_chunks_count: number;
  docs_without_embeddings: number;
  refs_without_embeddings: number;
  pending_reembed_count: number;
  stale_model_count: number;
  chat: ChatIndexStats;
}

type ChatIndexState = 'on' | 'skill_disabled' | 'embeddings_unconfigured';

/** pending/stale are null while indexing is off — never 0, which would read as "all indexed". */
interface ChatIndexStats {
  state: ChatIndexState;
  chunks: number;
  pending_messages: number | null;
  stale_chunks: number | null;
}

const CHAT_OFF_KEY = {
  skill_disabled: 'chatIndexOffSkill',
  embeddings_unconfigured: 'chatIndexOffEmbeddings',
} as const;

function StatItem({ label, value, alert }: { label: string; value: number; alert?: boolean }) {
  return (
    <li>
      {label}: <span className={`tabular-nums ${alert ? 'text-red font-semibold' : 'text-text-dim'}`}>{value}</span>
    </li>
  );
}

export function EmbeddingsTab() {
  const [stats, setStats] = useState<EmbeddingStats | null>(null);
  const { t } = useTranslation();
  const showToast = useAppStore(s => s.showToast);

  const loadStats = useCallback(async () => {
    try {
      const data = await apiClient.get('/admin/embeddings/stats');
      setStats(data);
    } catch {
      showToast(t('failedToLoadEmbeddingStats'), 'error');
    }
  }, [showToast, t]);

  useEffect(() => {
    loadStats();
  }, [loadStats]);

  const handleEmbedMissing = async () => {
    try {
      const data = await apiClient.post('/admin/embeddings/embed-missing', {});
      if (data.started === false && data.error) {
        showToast(data.error, 'error');
        return;
      }
      showToast(t('embedEnqueued', { count: data.count }), 'info');
    } catch {
      showToast(t('failedToStartEmbedding'), 'error');
    }
  };

  const handleIndexChats = async () => {
    try {
      const data = await apiClient.post('/admin/embeddings/index-chats', {});
      if (data.started === false) {
        // WHY: the backend refuses with the index state token, not prose.
        const offKey = CHAT_OFF_KEY[data.error as keyof typeof CHAT_OFF_KEY];
        showToast(t(offKey ?? 'failedToStartChatIndex'), 'error');
        return;
      }
      showToast(t('chatIndexEnqueued', { count: data.count }), 'info');
      loadStats();
    } catch {
      showToast(t('failedToStartChatIndex'), 'error');
    }
  };

  const missing = stats
    ? stats.docs_without_embeddings + stats.refs_without_embeddings + stats.pending_reembed_count + stats.stale_model_count
    : 0;
  const chat = stats?.chat;
  const chatWork = chat?.state === 'on' ? (chat.pending_messages ?? 0) + (chat.stale_chunks ?? 0) : 0;

  return (
    <div className="space-y-6">
      <CenterHeading>{t('embeddings')}</CenterHeading>

      {stats && (
        <ul className="list-disc pl-5 space-y-1 text-sm text-text">
          <StatItem label={t('chunksInIndex')} value={stats.doc_chunks_count} />
          <StatItem label={t('docsWithoutEmbeddings')} value={stats.docs_without_embeddings} />
          <StatItem label={t('refsWithoutEmbeddings')} value={stats.refs_without_embeddings} />
          <StatItem label={t('embeddingFailed')} value={stats.pending_reembed_count} alert={stats.pending_reembed_count > 0} />
          <StatItem label={t('embeddingStaleModel')} value={stats.stale_model_count} alert={stats.stale_model_count > 0} />
        </ul>
      )}

      {chat && (
        <div className="space-y-1">
          <div className="text-xs text-text-dim">{t('chatIndex')}</div>
          <ul className="list-disc pl-5 space-y-1 text-sm text-text">
            <StatItem label={t('chatChunksInIndex')} value={chat.chunks} />
            {chat.state === 'on' ? (
              <>
                <StatItem label={t('chatPendingMessages')} value={chat.pending_messages ?? 0} alert={(chat.pending_messages ?? 0) > 0} />
                <StatItem label={t('chatStaleChunks')} value={chat.stale_chunks ?? 0} alert={(chat.stale_chunks ?? 0) > 0} />
              </>
            ) : (
              <li className="text-text-dim" data-chat-index-off>{t(CHAT_OFF_KEY[chat.state])}</li>
            )}
          </ul>
        </div>
      )}

      {/* One grid = ONE shared button column (equal widths, styling.md lesson);
          the hint spans take the rest of the row. */}
      <div className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-3">
        <Button variant="primary" onClick={handleEmbedMissing} disabled={missing === 0}>
          {t('embedNow')}
        </Button>
        <span className="text-xs text-text-dim">{t('embedNowHint')}</span>

        <Button onClick={handleIndexChats} disabled={chatWork === 0}>
          {t('indexChatsNow')}
        </Button>
        <span className="text-xs text-text-dim">{t('indexChatsNowHint')}</span>
      </div>
    </div>
  );
}
