/** Project list split into own / shared sections, create-project form, and the card edit modal. Rendered at /projects route. */
// ARCH: Extracted from App.tsx — page component with its own data fetching.

import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAppStore } from '../store/app-store';
import { getLogoutEpoch } from '../store/logout-handlers';
import { useUIStore } from '../store/ui-store';
import { useShallow } from 'zustand/react/shallow';
import { apiClient } from '../api/client';
import { listProjects } from '../api/projects';
import type { AccessLevel, Project } from '../types';
import { docUrl } from '../utils/routing';
import { prefetchEditor } from '../utils/editor-chunk';
import { OPEN_LAST_DOCUMENT } from '../hooks/useOpenLastDocument';
import { FolderPlus, Pencil, Users } from 'lucide-react';
import { Button, IconButton, Modal } from '../components/ui';
// WHY: direct path, not the '../components/ui' barrel — the Dashboard tests
// mock the barrel with only the interactive components.
import { CenterHeading } from '../components/ui/CenterHeading';
import { ProjectForm } from './ProjectForm';
import { useTranslation } from '../i18n';

/** Access badge on a shared project card: commentator = warm-strong,
 * readonly = red; full access carries no badge, like an own project. */
const ACCESS_BADGE: Partial<Record<AccessLevel, { label: 'notesAccess' | 'roAccess'; className: string }>> = {
  commentator: { label: 'notesAccess', className: 'bg-[var(--warm-strong)] text-warm-ink' },
  readonly: { label: 'roAccess', className: 'bg-[rgba(220,60,60,0.18)] text-red' },
};

type Section = 'own' | 'shared';
const SECTIONS: Section[] = ['own', 'shared'];
const PROJECT_PAGE = 50;

/** Section of a store row for the CURRENT user, read at resolve time. */
function sectionOf(p: Project): Section {
  return p.owner_id === useAppStore.getState().currentUser?.user_id ? 'own' : 'shared';
}

/**
 * Per-section scroll paging of the flat `app-store.projects` (own / shared),
 * `page.length === PROJECT_PAGE` ⇒ more. Page 0 REPLACES its section's rows
 * (keeps the other section's), page N appends deduped by project_id.
 * WHY: per-section seq/loading/hasMore — the two sections load concurrently,
 * one shared seq would drop the first page-0 response. Every merge reads
 * getState(): the store setter is not functional.
 */
function useSectionPaging(onError: () => void) {
  const seq = useRef<Record<Section, number>>({ own: 0, shared: 0 });
  const loading = useRef<Record<Section, boolean>>({ own: false, shared: false });
  const hasMore = useRef<Record<Section, boolean>>({ own: false, shared: false });
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;

  const loadPage = useCallback(async (section: Section, offset: number) => {
    // WHY: the sign-out empties the list, which scrolls a sentinel into view; the 401 of
    // that load would reload the page under the sign-in form.
    if (!useAppStore.getState().currentUser) return;
    const id = ++seq.current[section];
    loading.current[section] = true;
    // WHY the epoch too: a page that lands after a sign-out holds the previous user's projects.
    const epoch = getLogoutEpoch();
    const superseded = () => id !== seq.current[section] || epoch !== getLogoutEpoch();
    try {
      const page = await listProjects({ scope: section, offset, limit: PROJECT_PAGE });
      if (superseded()) return;
      const { projects, setProjects } = useAppStore.getState();
      if (offset === 0) {
        setProjects([...projects.filter(p => sectionOf(p) !== section), ...page]);
      } else {
        const known = new Set(projects.map(p => p.project_id));
        setProjects([...projects, ...page.filter(p => !known.has(p.project_id))]);
      }
      hasMore.current[section] = page.length === PROJECT_PAGE;
    } catch (err) {
      if (superseded()) return;
      console.error('Failed to load projects', err);
      onErrorRef.current();
    } finally {
      if (id === seq.current[section]) loading.current[section] = false;
    }
  }, []);

  const loadFirstPages = useCallback(
    () => Promise.all(SECTIONS.map(section => loadPage(section, 0))),
    [loadPage],
  );

  // One observer for both sentinels; the section comes from entry.target's
  // data-section. jsdom has no IntersectionObserver — the guard keeps tests working.
  const observerRef = useRef<IntersectionObserver | null>(null);
  const ensureObserver = useCallback(() => {
    if (observerRef.current) return observerRef.current;
    if (typeof IntersectionObserver === 'undefined') return null;
    observerRef.current = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const section = (entry.target as HTMLElement).dataset.section as Section;
        if (!hasMore.current[section] || loading.current[section]) continue;
        const count = useAppStore.getState().projects.filter(p => sectionOf(p) === section).length;
        void loadPage(section, count);
      }
    });
    return observerRef.current;
  }, [loadPage]);
  useEffect(() => () => observerRef.current?.disconnect(), []);

  // WHY: unobserve the previous element, not disconnect() — that would detach
  // the other section's sentinel too.
  const prevEl = useRef<Record<Section, HTMLDivElement | null>>({ own: null, shared: null });
  const ownSentinel = useCallback((el: HTMLDivElement | null) => {
    if (prevEl.current.own) observerRef.current?.unobserve(prevEl.current.own);
    prevEl.current.own = el;
    if (el) ensureObserver()?.observe(el);
  }, [ensureObserver]);
  const sharedSentinel = useCallback((el: HTMLDivElement | null) => {
    if (prevEl.current.shared) observerRef.current?.unobserve(prevEl.current.shared);
    prevEl.current.shared = el;
    if (el) ensureObserver()?.observe(el);
  }, [ensureObserver]);

  return { loadFirstPages, ownSentinel, sharedSentinel };
}

export function Dashboard() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const compactLayout = useUIStore(s => s.compactLayout);
  // WHY: a ref, not a dep — the load runs on mount/route change, never on a language switch.
  const tRef = useRef(t);
  tRef.current = t;
  const { projects, setProjects, setCurrentProject, currentUser } = useAppStore(useShallow(s => ({ projects: s.projects, setProjects: s.setProjects, setCurrentProject: s.setCurrentProject, currentUser: s.currentUser })));
  const [isCreating, setIsCreating] = useState(false);
  // The project whose edit modal is open (pencil, my_access === 'full' only).
  const [editing, setEditing] = useState<Project | null>(null);

  const { loadFirstPages, ownSentinel, sharedSentinel } = useSectionPaging(
    () => useAppStore.getState().showToast(tRef.current('failedToLoadProjects'), 'error'),
  );

  useEffect(() => {
    setCurrentProject(null);
    // WHY after the list: on a slow network the editor chunk would compete with it.
    void loadFirstPages().then(prefetchEditor);
  }, [loadFirstPages, setCurrentProject]);

  const handleCreateProject = async (name: string, description: string | null) => {
    try {
      const project = await apiClient.post('/projects', { name, description });
      setProjects([project, ...projects]);
      setIsCreating(false);
      navigate(docUrl(project.index_doc_id));
    } catch (err) {
      console.error('Failed to create project', err);
      useAppStore.getState().showToast(t('createProjectFailed'), 'error');
    }
  };

  // WHY: the project screen opens at once and finds the last-opened document itself
  // (useOpenLastDocument); waiting for that answer here leaves the click with no reaction.
  const handleProjectClick = (project: Project) => {
    navigate(`/projects/${project.project_id}`, { state: OPEN_LAST_DOCUMENT });
  };

  // Explicit try/catch (staged-archive handler shape, ReferencesPanel) — NOT
  // withOptimistic, which replaces the value wholesale with the API response.
  // The reconcile MERGES the PATCH row over the live row: the response is the
  // raw project record and lacks the list-endpoint joins (owner_name,
  // members_count) — replacing wholesale would drop them.
  const commitEdit = async (name: string, description: string | null) => {
    if (!editing) return;
    const project = editing;
    setEditing(null);
    if (name === project.name && description === (project.description ?? null)) return;
    setProjects(projects.map(p => (p.project_id === project.project_id ? { ...p, name, description } : p)));
    try {
      const updated: Project = await apiClient.patch(`/projects/${project.project_id}`, { name, description });
      setProjects(useAppStore.getState().projects.map(p => (p.project_id === project.project_id ? { ...p, ...updated } : p)));
    } catch (err) {
      console.error('Failed to update project', err);
      setProjects(useAppStore.getState().projects.map(p => (p.project_id === project.project_id ? { ...p, name: project.name, description: project.description } : p)));
      useAppStore.getState().showToast(t('updateProjectFailed'), 'error');
    }
  };

  const renderCard = (project: Project) => {
    const badge = project.owner_id !== currentUser?.user_id && project.my_access ? ACCESS_BADGE[project.my_access] : null;
    const isOwn = project.owner_id === currentUser?.user_id;
    const members = project.members_count ?? 0;
    const showOwner = !isOwn && !!project.owner_name;
    return (
      <div
        key={project.project_id}
        onClick={() => handleProjectClick(project)}
        className="group min-w-0 p-5 bg-surface border border-border-soft cursor-pointer hover:bg-surface2 project-card"
      >
        <div className="flex items-start justify-between gap-2">
          {/* WHY: a long name truncates with an ellipsis (like the breadcrumb's project
              name) instead of overflowing the card; the access badge never shrinks. */}
          <h3 className="flex min-w-0 text-base font-semibold text-text whitespace-nowrap">
            <span className="truncate">{project.name}</span>
            {badge && (
              <span data-access-badge={project.my_access} className={`${badge.className} shrink-0 whitespace-pre pl-0.5 select-none`}>
                {` ${t(badge.label)}`}
              </span>
            )}
          </h3>
          {project.my_access === 'full' && (
            <IconButton
              title={t('editProject')}
              className="shrink-0 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100"
              onClick={(e) => {
                e.stopPropagation();
                setEditing(project);
              }}
            >
              <Pencil size={14} />
            </IconButton>
          )}
        </div>
        {project.description && (
          <div data-description className="text-sm text-text-dim mt-1 line-clamp-5 whitespace-pre-line">
            {project.description}
          </div>
        )}
        {(showOwner || members > 0) && (
          <div data-meta className="text-xs text-text-dim mt-0.5 flex items-center gap-1">
            {showOwner && <span className="truncate">{project.owner_name}</span>}
            {showOwner && members > 0 && <span aria-hidden="true">|</span>}
            {members > 0 && (
              <>
                <Users size={11} />
                <span>{members}</span>
              </>
            )}
          </div>
        )}
      </div>
    );
  };

  // WHY: split on owner_id, not is_owner_like — an admin with a member row is
  // owner-like but the project is still someone else's, so it is "shared".
  const ownProjects = projects.filter(p => p.owner_id === currentUser?.user_id);
  const sharedProjects = projects.filter(p => p.owner_id !== currentUser?.user_id);

  return (
    <div className="h-full overflow-y-auto">
    {/* WHY: gutters follow the same compact query as the chat and header, so a
        portrait tablet gets phone gutters too. */}
    <div className={`max-w-[800px] mx-auto ${compactLayout ? 'py-6 px-4' : 'py-12 px-8'}`}>
      <section className="mb-10" data-section="own">
        <div className="flex items-center justify-between gap-2 pb-1.5 border-b border-border mb-3">
          {/* Text-only variant: the flex row above carries the rule (heading + create button). */}
          <CenterHeading as="h2" className="text-ui-md font-semibold text-text">{t('myProjects')}</CenterHeading>
          <Button variant="primary" onClick={() => setIsCreating(true)}>
            <FolderPlus size={16} />
            {t('newProject')}
          </Button>
        </div>

        {isCreating && (
          <div className="mb-3 p-5 bg-surface border border-border">
            <div className="font-medium mb-3 text-text">{t('createNewProject')}</div>
            <ProjectForm
              initialName=""
              initialDescription=""
              submitLabel={t('create')}
              onSubmit={(name, description) => { void handleCreateProject(name, description); }}
              onCancel={() => setIsCreating(false)}
            />
          </div>
        )}

        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(320px,100%),1fr))] gap-3">
          {ownProjects.map(renderCard)}
          {ownProjects.length === 0 && !isCreating && (
            <div className="col-span-full p-12 text-center border-2 border-dashed border-border text-text-dim">
              {t('noProjectsYet')}
            </div>
          )}
        </div>
        <div ref={ownSentinel} data-section="own" className="h-px" />
      </section>

      {sharedProjects.length > 0 && (
        <section data-section="shared">
          <CenterHeading as="h2">{t('sharedProjects')}</CenterHeading>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(320px,100%),1fr))] gap-3">
            {sharedProjects.map(renderCard)}
          </div>
          <div ref={sharedSentinel} data-section="shared" className="h-px" />
        </section>
      )}

      <Modal open={editing !== null} onClose={() => setEditing(null)} title={t('editProject')} closeLabel={t('close')}>
        {editing && (
          <ProjectForm
            initialName={editing.name}
            initialDescription={editing.description ?? ''}
            submitLabel={t('save')}
            onSubmit={(name, description) => { void commitEdit(name, description); }}
            onCancel={() => setEditing(null)}
          />
        )}
      </Modal>
    </div>
    </div>
  );
}
