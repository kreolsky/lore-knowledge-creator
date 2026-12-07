/** Media bar for references with uploaded files: image preview (with a hover
 * overlay of file actions), audio player, file download card — each carrying
 * MediaFileActions (download + armed file delete) so the file's actions live ON
 * the media, not in the header. On the public-share surface (/s/:token) the
 * same bar renders with canEdit=false (download only) and referenceFileUrl
 * routes through the anonymous /api/public/{token}/files/… surface. A PDF ref
 * (markdown + .pdf file_path) renders nothing here — its open-original action
 * lives in the banner, beside the download menu. Audio uses the custom
 * AudioPlayer (not native <audio controls>) so the speed menu can open
 * downward — see AudioPlayer.tsx for why.
 */

import { FileArchive } from 'lucide-react';
import { useTranslation } from '../../i18n';
import { pressedSize } from '../../chat/attach-image';
import { useAppStore } from '../../store/app-store';
import { formatBytes } from '../../utils/format-bytes';
import { Reference } from '../../types';
import { referenceFileUrl } from '../../utils/reference-url';
import { AudioPlayer } from './AudioPlayer';
import { MediaFileActions } from './MediaFileActions';

interface Props {
  reference: Reference;
  /** Delete is an edit action — viewers and public shares get download only. */
  canEdit: boolean;
}

export function ReferenceMediaBar({ reference, canEdit }: Props) {
  const { t } = useTranslation();
  const modelImageMaxPixels = useAppStore(s => s.modelImageMaxPixels);
  if (!reference.file_path) return null;

  // referenceFileUrl routes through the anonymous /api/public/{token}/files/…
  // when a public-share context is active (avoids the authed 401 on /s/:token).
  const fileUrl = referenceFileUrl(reference.reference_id, reference.file_path);

  if (reference.media_type === 'image') {
    const { width, height } = reference.file_meta ?? {};
    const modelSize = width && height && modelImageMaxPixels
      ? pressedSize(width, height, modelImageMaxPixels)
      : null;
    return (
      <div className="flex flex-col items-center px-4">
        {/* relative group — the actions plate sits over the picture's top-right
            corner and shows on hover / focus-within, and always on devices without
            hover (touch) so a tap never arms an invisible delete; bg-surface plate so
            the icons read over any picture. No rounded corners (project rule).
            WHY: the width cap sits on the wrapper, not the <img> — a percentage
            cap on the img resolves against a wrapper sized BY the img, so a
            large file stretched the wrapper to the full row: the picture went
            left and the plate floated past its right edge.
            WHY: the plate rides a zero-height sticky row (not absolute) so it stays
            pinned to the viewport's top while a tall picture scrolls under it, and
            stops at the picture's bottom; overflow-clip (not hidden — hidden would
            make the wrapper the sticky scroller) keeps it from spilling past. */}
        <div className="relative group overflow-clip max-w-[clamp(720px,100%,864px)]">
          <div className="sticky top-0 z-10 h-0 flex items-start justify-end">
            <div className="mt-2 mr-2 flex items-center gap-1 p-1 bg-surface opacity-0 group-hover:opacity-100 focus-within:opacity-100 [@media(hover:none)]:opacity-100">
              <MediaFileActions reference={reference} canEdit={canEdit} size="md" />
            </div>
          </div>
          <img
            src={fileUrl}
            alt={reference.title}
            className="block object-contain max-w-full"
          />
        </div>
        {modelSize && (
          <div className="mt-1 text-ui-xs text-text-dim">
            {t('referenceModelImageSize', { size: `${modelSize.width}×${modelSize.height}` })}
          </div>
        )}
      </div>
    );
  }

  if (reference.media_type === 'file') {
    const originalName = reference.file_meta?.original_name || reference.title;
    return (
      <div className="flex justify-center py-2 border-b border-border-soft bg-surface2">
        {/* WHY: one flat 32px row with the AudioPlayer's geometry (h-8 px-1 gap-2,
            32px leading slot, actions trailing) — a file bar and a player bar
            read as one component, no card-in-a-plate. */}
        <div className="w-full px-[10px] max-w-[clamp(720px,100%,864px)]">
          <div className="flex items-center gap-2 w-full h-8 px-1 min-w-0" role="group" aria-label={originalName}>
            <span className="w-8 h-8 flex items-center justify-center shrink-0 text-text-dim">
              <FileArchive size={16} />
            </span>
            {/* items-baseline: the small size sits on the name's baseline;
                -ml-2.5 leaves a 6px gap between the icon glyph and the name. */}
            <div className="-ml-2.5 flex items-baseline gap-2 min-w-0">
              <a
                href={fileUrl}
                download={originalName}
                title={t('download')}
                className="min-w-0 text-base truncate no-underline text-text-muted hover:text-text transition-colors"
              >
                {originalName}
              </a>
              <span className="shrink-0 text-text-muted text-ui-xs tabular-nums">
                {reference.file_meta?.file_size !== undefined
                  ? formatBytes(reference.file_meta.file_size)
                  : t('fileReference')}
              </span>
            </div>
            <div className="ml-auto flex items-center gap-1 shrink-0">
              <MediaFileActions reference={reference} canEdit={canEdit} size="md" />
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (reference.media_type !== 'audio') return null;

  return (
    <div className="flex justify-center py-2 border-b border-border-soft bg-surface2">
      <div className="w-full px-[10px] max-w-[clamp(720px,100%,864px)]">
        <AudioPlayer
          src={fileUrl}
          title={reference.title}
          durationSec={reference.file_meta?.duration_sec}
          downloadUrl={fileUrl}
          downloadName={reference.file_meta?.original_name || reference.title}
          trailing={<MediaFileActions reference={reference} canEdit={canEdit} showDownload={false} size="md" />}
        />
      </div>
    </div>
  );
}
