/** Note CRUD operations via chat sessions API + real-time collab event listeners. */
// ARCH: Bridges note UI to chat sessions API (is_note=true). Uses note-chat-store
// for session state instead of stale /documents/{id}/notes endpoints.
// INVARIANT: root list — newest first; thread — chronological (newest last).  Why: the root list shows newest sessions first; a thread is chronological (newest last) so the conversation reads top-to-bottom.
// ARCH: Always loads from parent document_id — backend returns doc + ref sessions.
// Client-side groups by reference_id for document mode, filters for ref mode.

import { useEffect, useCallback, useMemo } from 'react';
import { useAppStore } from '../store/app-store';
import { useNoteStore } from '../store/note-store';
import { exitNoteThread } from '../store/note-exit';
import { useNoteChatStore } from '../store/note-chat-store';
import { useUIStore, useDocState } from '../store/ui-store';
import { readRefOpenMode, showsBothPanes, refIsScope } from '../store/ui-store/documents-slice';
import { emit } from '../events';
import { useEvent } from './useEvent';
import type { ChatSession } from '../types';

/**
 * Pure predicate for the split-mode notes list (extracted for testability — the hook
 * memo itself is covered by manual testing per testing.md).
 *
 * In split view BOTH the document (left) and the open reference (right) are visible,
 * so the merged list shows every document note (reference_id === null) plus notes
 * attached to the OPEN reference, and excludes notes of any OTHER reference.
 */
function selectSplitNoteItems(items: ChatSession[], openRefId: string): ChatSession[] {
  return items.filter(s => s.reference_id == null || s.reference_id === openRefId);
}

// Mounted thread hosts (NotesPanel instances). Read only by the departure check below.
let mountedNoteHosts = 0;

export function useNoteCrud() {
  const currentDocument = useAppStore(s => s.currentDocument);
  const rawReference = useAppStore(s => s.currentReference);
  const currentProject = useAppStore(s => s.currentProject);
  const activeNoteThreadId = useNoteStore(s => s.activeNoteThreadId);
  const setActiveNoteThreadId = useNoteStore(s => s.setActiveNoteThreadId);
  const pendingNav = useNoteStore(s => s.pendingNoteNavigation);

  const noteSessions = useNoteChatStore(s => s.sessions);
  const sessionsLoading = useNoteChatStore(s => s.sessionsLoading);
  const activeNoteSessionId = useNoteChatStore(s => s.activeSessionId);
  const loadSessions = useNoteChatStore(s => s.loadSessions);
  const deleteSession = useNoteChatStore(s => s.deleteSession);

  const refOpenMode = readRefOpenMode(useDocState(currentDocument?.document_id ?? null), useUIStore(s => s.compactLayout));
  // Panel quick preview: notes are the DOCUMENT's (decision A — no notes on the
  // preview). Reading the open reference through the ONE projection drops both
  // isRefMode and isSplitMode to their document values while a ref is previewed.
  const currentReference = refIsScope(refOpenMode) ? rawReference : null;
  const isRefMode = !!currentReference;
  // WHY: split mode shows BOTH columns, so the
  // notes list merges document + open-reference notes. Discriminator must NOT
  // collapse onto isRefMode (which is true in single-editor-with-reference too,
  // where the document is hidden and its notes have no visible anchor target).
  const isSplitMode = !!currentReference && !!currentDocument && showsBothPanes(refOpenMode);

  useEffect(() => {
    if (!currentProject || !currentDocument) {
      useNoteChatStore.getState().reset();
    }
  }, [currentProject, currentDocument]);

  // A thread chosen before the notes list has loaded opens once its session arrives.
  // WHY a boolean dep, not the list: createNoteSession commits the new session while the
  // previous thread is still the chosen one; a list dep would re-open the previous one.
  const threadSessionLoaded = noteSessions.some(s => s.session_id === activeNoteThreadId);
  useEffect(() => {
    if (!activeNoteThreadId || !threadSessionLoaded) return;
    const store = useNoteChatStore.getState();
    if (store.activeSessionId !== activeNoteThreadId) store.setActiveSession(activeNoteThreadId);
  }, [activeNoteThreadId, threadSessionLoaded]);

  useEffect(() => {
    if (!pendingNav) return;
    const store = useNoteChatStore.getState();
    if (!store.sessions.some(s => s.session_id === pendingNav.noteId)) return;
    useNoteStore.getState().setPendingNoteNavigation(null);
    useNoteStore.getState().setActiveNoteThreadId(pendingNav.noteId, currentDocument?.document_id);
    store.setActiveSession(pendingNav.noteId);
    emit('scroll-to-note-in-editor', { noteId: pendingNav.noteId });
  }, [noteSessions, currentDocument?.document_id, pendingNav]);

  const projectId = currentProject?.project_id;
  const documentId = currentDocument?.document_id;
  useEvent('document-deleted', useCallback(() => {
    if (projectId && documentId) {
      loadSessions(projectId, documentId);
    }
  }, [projectId, documentId, loadSessions]));

  // See SYSTEM: note-realtime — apply best-effort remote
  // nudges idempotently. The actor's own client also receives the broadcast frame and
  // dedups by id (store helpers). Events are nudges, not state — receivers reconcile on
  // the next loadSessions (scope change) if a frame is missed.
  useEvent('collab-note-created', useCallback((session: { session_id: string; [k: string]: unknown }) => {
    const store = useNoteChatStore.getState();
    // Idempotent: the actor's optimistic prepend already holds this id → skip.
    if (store.sessions.some(s => s.session_id === session.session_id)) return;
    // Minimal frame (system-note path: session_id only, no preview fields) → the note's
    // display is derived server-side, so refresh the list rather than upsert an empty card.
    const isFullSession = session.is_note !== undefined
      || session.first_message_preview !== undefined
      || session.created_at !== undefined
      || session.updated_at !== undefined;
    if (!isFullSession) {
      if (projectId && documentId) {
        void store.loadSessions(projectId, documentId);
      }
      return;
    }
    store.upsertSession(session as unknown as Parameters<typeof store.upsertSession>[0]);
  }, [projectId, documentId]));

  useEvent('collab-note-updated', useCallback((payload: { action: string; session_id: string; [k: string]: unknown }) => {
    type ApplyMsg = Parameters<ReturnType<typeof useNoteChatStore.getState>['applyMessageChange']>[0];
    useNoteChatStore.getState().applyMessageChange(payload as unknown as ApplyMsg);
  }, []));

  useEvent('collab-note-deleted', useCallback(({ sessionId }: { sessionId: string }) => {
    useNoteChatStore.getState().removeSession(sessionId);
  }, []));

  const handleDelete = useCallback(async (sessionId: string) => {
    if (useAppStore.getState().accessLevel === 'readonly') return;
    await deleteSession(sessionId);
    if (useNoteStore.getState().activeNoteThreadId === sessionId) {
      setActiveNoteThreadId(null);
    }
  }, [deleteSession, setActiveNoteThreadId]);

  // The discard-empty + tab-restore rules live in the shared exitNoteThread
  // (store/note-exit.ts) — the same path NoteChatView's Escape takes.
  const exitThread = useCallback(() => {
    exitNoteThread(currentDocument?.document_id ?? null);
  }, [currentDocument?.document_id]);

  useEffect(() => {
    mountedNoteHosts += 1;
    return () => { mountedNoteHosts -= 1; };
  }, []);

  // WHY: leaving a NEW note's thread by any route — switching the right-panel tab,
  // closing the panel, switching document — cancels it while it is untouched, the
  // same as back/Esc. An abandoned empty note kept the notes tab tinted as
  // "a thread is open" and later surfaced as an untitled empty card in the list.
  // WHY microtask: StrictMode's dev double-invoke runs this cleanup and re-runs the
  // effects synchronously; the deferred check sees the panel still showing the same
  // thread and leaves it alone.
  useEffect(() => {
    const sessionId = activeNoteThreadId;
    if (!sessionId) return;
    return () => {
      queueMicrotask(() => {
        const stillShown = mountedNoteHosts > 0
          && useNoteStore.getState().activeNoteThreadId === sessionId;
        if (stillShown) return;
        if (useNoteChatStore.getState().discardIfFresh(sessionId)) {
          useNoteStore.getState().clearNoteThread(sessionId);
        }
      });
    };
  }, [activeNoteThreadId]);

  const currentReferenceId = currentReference?.reference_id ?? null;
  const noteItems = useMemo(() => {
    // M2: sort a COPY, not the store array the
    // selector returns — mutating it corrupts the store snapshot other selectors read.
    const items = [...noteSessions]
      .sort((a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime());
    // WHY: in split view both columns are visible,
    // so show ALL document notes (anchored + anchorless) plus the open reference's
    // notes. This branch runs BEFORE the ref-mode filter because isSplitMode implies
    // isRefMode (currentReference set) — the ref-mode filter would otherwise drop
    // anchored doc notes and keep only reference notes.
    if (isSplitMode && currentReferenceId) {
      return selectSplitNoteItems(items, currentReferenceId);
    }
    // A document note anchored to the document's text is hidden while the reference
    // is shown; the document-wide ones stay.
    if (isRefMode && currentReferenceId) {
      return items.filter(s =>
        s.reference_id === currentReferenceId
        || (s.reference_id === null && !s.anchor_rel_start),
      );
    }
    return items;
  }, [noteSessions, isSplitMode, isRefMode, currentReferenceId]);

  return {
    isRefMode,
    isSplitMode,
    noteItems,
    sessionsLoading,
    activeNoteSessionId,
    handleDelete,
    exitThread,
  };
}
