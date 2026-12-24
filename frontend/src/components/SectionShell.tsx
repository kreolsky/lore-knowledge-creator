/**
 * SectionShell — layout chrome for the admin panel and the cabinet: the left
 * rail (same `left-tab-bar` / `left-bar-tab` chrome as a project), a resizable
 * aside that is always shown, and the page body in the center slot.
 *
 * NOT a ProjectShell reuse, by design: ProjectShell mounts useDocumentNavigation
 * and writes ui-store panel prefs that persist into a project's UI state — a
 * section's choices must never land there. The aside width goes through the
 * props to GLOBAL per-user prefs (`/preferences/_global`), never a project blob
 * (useSectionAsideWidth).
 *
 * The aside's top row is the back button: it navigates to the app-store's
 * sectionOrigin (where the user entered the section from), degrading to
 * /projects + "My projects" when no origin is stored.
 *
 * When the section was entered FROM a project (origin.fromProject), the left
 * rail shows ONE inherited tab: the project's Documents
 * tab (same icon/title as ProjectPage's docs tab), navigating to origin.path.
 * Never `active` — the section aside shows sections, not documents. Rendered
 * by the shell (not the pages) because both pages would duplicate it and the
 * shell already owns the origin fallback. It does NOT touch ui-store on click:
 * the project restores its own persisted sidebarTab/sidebarOpen, and the
 * button's contract is "go back where I was".
 */

import type React from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, FileText } from 'lucide-react';
import { useResizer } from '../hooks/useResizer';
import { useAppStore } from '../store/app-store';
import { UserControls } from './UserControls';
import { Button } from './ui';
import { useTranslation } from '../i18n';
import s from './Sidebar.module.css';

/** An aside row: one entity name per line, doc-item chrome, highlighted when
 *  selected. Lives here (not in the pages) because the raw <button> carrying
 *  the .doc-item hover-chain is exempt from forbid-elements only in this file. */
export function SectionAsideRow({ label, selected, icon, onSelect }: { label: string; selected: boolean; icon?: React.ReactNode; onSelect?: () => void }) {
  return (
    <button
      className={`doc-item w-full text-left ${selected ? 'active' : ''}`}
      onClick={onSelect}
      title={label}
    >
      {icon && <span className="doc-icon flex items-center">{icon}</span>}
      <span className="truncate">{label}</span>
    </button>
  );
}

interface SectionShellProps {
  renderCenter: () => React.ReactNode;
  renderAside: () => React.ReactNode;
  /** Seeds the resizer ONCE (useResizer is a one-time seed). */
  initialAsideWidth?: number;
  /** Fires with the final width on drag end. */
  onAsideWidthChange?: (width: number) => void;
}

export function SectionShell({ renderCenter, renderAside, initialAsideWidth, onAsideWidthChange }: SectionShellProps) {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const sectionOrigin = useAppStore(st => st.sectionOrigin);

  // INVARIANT: the aside never snap-closes.
  // Why: it holds the section menu and the back button, and no control on the
  // page could reopen it.
  const resizer = useResizer({
    side: 'left',
    defaultWidth: 220,
    minWidth: 140,
    maxWidth: 500,
    snapCloseThreshold: -Infinity,
    initialWidth: initialAsideWidth,
    onWidthChange: onAsideWidthChange,
  });

  const origin = sectionOrigin ?? { path: '/projects', label: t('projects'), fromProject: false };

  return (
    <div data-testid="section-shell" className="flex h-full overflow-hidden">
      <div className="flex shrink-0 h-full">
        <div className="left-tab-bar">
          <div className="flex flex-col items-center gap-0.5">
            {/* Inherited Documents tab — the project's docs icon as a return
                button. */}
            {origin.fromProject && (
              <button
                className="left-bar-tab"
                onClick={() => navigate(origin.path)}
                title={t('tabDocuments')}
              >
                <FileText size={15} />
              </button>
            )}
          </div>
          <div className="flex-1" />
          <UserControls layout="vertical" />
        </div>

        <aside className={s.sidebar} style={{ width: resizer.width }}>
          <div className="flex flex-col h-full">
            {/* Back button: same dashed button as the tree's "Add document",
                in the document-row font (13px). truncate keeps a long document
                title from wrapping or overflowing the aside. */}
            <div className="px-[3px] pt-[10px]">
              <Button variant="dashed" onClick={() => navigate(origin.path)} title={origin.label}>
                <ArrowLeft size={14} className="shrink-0" />
                <span className="truncate">{origin.label}</span>
              </Button>
            </div>
            {renderAside()}
          </div>
        </aside>
      </div>

      <div className="resizer" ref={resizer.resizerRef} />

      <main className="flex-1 flex flex-col h-full overflow-hidden min-w-0">
        {renderCenter()}
      </main>
    </div>
  );
}
