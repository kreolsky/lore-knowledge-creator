/**
 * AI Chat panel — right panel tab for LLM conversations.
 *
 * Composes ChatHeader (session/model selectors), MessageList (message tree),
 * and ChatInput (send/stop/mic). Uses separate chat-store (not app-store).
 *
 * The entire panel is a drop zone — images add to pending images, any other
 * file (full access) uploads into the sender's sandbox workspace as a pending
 * file; both show in ChatInput's chip strip.
 */

import { useCallback, useEffect } from 'react';
import { ChatHeader } from './chat/ChatHeader';
import { MessageList } from './chat/MessageList';
import { ChatInput } from './chat/ChatInput';
import { ChatClarifyPopover } from './chat/ChatClarifyPopover';
import { ChildRunView } from './chat/ChildRunView';
import { ChatUnavailableNotice, useChatUnavailable } from './chat/ChatUnavailableNotice';
import { useTranslation } from '../i18n';
import { useChatStore, chatAttachSurface } from '../store/chat-store';
import { useAppStore } from '../store/app-store';
import { useUIStore, selectChatMode } from '../store/ui-store';
import { useImageDropHandlers } from '../hooks/useImageDropHandlers';
import { registerLogoutHandler } from '../store/logout-handlers';
import { sendTelemetry } from '../telemetry/telemetry';
import {
  isChatScopeLoaded,
  markChatScopeLoaded,
  resetChatScopeTracker,
} from '../chat/scope-tracker';

/**
 * Reset the module-level scope tracker so a re-login in the same
 * tab forces the scope-effect to treat the scope as changed and call loadSessions.
 * Without this, the tracker survives a soft logout and a same-scope reopen
 * (scopeChanged === false) skips loadSessions entirely — leaving the panel on whatever
 * the store holds (empty after reset, but the project's chats would never load until a
 * navigation). Registered into the logout registry at module load.
 */
registerLogoutHandler(resetChatScopeTracker);

export function ChatPanel() {
  const { t } = useTranslation();
  const projectId = useAppStore(s => s.currentProject?.project_id);
  const documentId = useAppStore(s => s.currentDocument?.document_id);
  const chatMode = useUIStore(selectChatMode);
  const loadSessions = useChatStore(s => s.loadSessions);
  const addPendingFile = useChatStore(s => s.addPendingFile);
  // Files land in the sender's sandbox workspace — a full-access privilege
  // (the upload route refuses everyone else the same way).
  const takesFiles = useAppStore(s => s.accessLevel === 'full');
  const addFile = useCallback((file: File) => {
    if (projectId && takesFiles) addPendingFile(projectId, file);
  }, [projectId, takesFiles, addPendingFile]);
  const chatUnavailable = useChatUnavailable();
  const { isDragging, dragHandlers } = useImageDropHandlers({
    surface: chatAttachSurface,
    addFile: takesFiles ? addFile : undefined,
    enabled: !chatUnavailable,
  });

  // ARCH: the active chat is PROJECT-SCOPED and
  // persists across document navigation. loadSessions fires on PROJECT change only —
  // switching documents within a project keeps the same chat open (no reload, no
  // re-resolve). The tracker holds only the project so a doc switch is a no-op.
  // WHY: the last scope this effect loaded is tracked at MODULE level
  // (chat/scope-tracker), NOT in a component-local ref. Why: switching the right
  // panel tab unmounts ChatPanel, which would reset a useRef; on return the
  // effect would see a spurious scope change. A module-level tracker survives
  // remount, so a tab round-trip with an unchanged project is a no-op.
  // INVARIANT: documentId is read in-deps so it is current at the moment the
  // project changes (project + doc change together), but the load is gated on the
  // PROJECT only.  Why: the load gates on PROJECT (not doc) so an unchanged-project tab round-trip is a no-op; documentId is in-deps only to be current at project-change. "Chat with Reference" marks the scope loaded itself so this
  // effect skips its own reload (which would restore an old chat and overwrite the
  // null/ghost chat openChatWithReference just set).
  const activeSessionId = useChatStore(s => s.activeSessionId);
  // The subagent child run view, opened from a settled `subagent` plate: an
  // overlay OVER the panel (plan subagent-conversation-view). Keyed by the
  // child so another child starts the view clean.
  const childView = useChatStore(s => s.childView);
  useEffect(() => {
    if (!activeSessionId) {
      useChatStore.setState({ pendingInputFocus: true });
    }
    // WHY: mount-only — focus the input when the panel opens with no chat; a later chat change is no reason to steal focus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    // Chat mode loads with the project alone: its chat starts with no document open,
    // and a document-less listing is gated on the project (server).
    if (!projectId || (!documentId && !chatMode)) return;
    // Load once per project; document switches within a project are a no-op.
    if (isChatScopeLoaded(projectId)) {
      const { sessions, chatScopeLoading, activeSessionId: active } = useChatStore.getState();
      // WHY: "loaded" with nothing listed is either a genuinely empty project or a
      // store wiped behind the tracker's back (the empty-history-until-F5 report);
      // the server log tells the two apart by what preceded it (client/chat-reset).
      if (sessions.length === 0 && !chatScopeLoading) {
        sendTelemetry({
          category: 'client', kind: 'chat-scope-empty', project_id: projectId,
          detail: { active_session: active, document: documentId ?? null },
        });
      }
      return;
    }
    markChatScopeLoaded(projectId);
    loadSessions(projectId, documentId);
  }, [projectId, documentId, chatMode, loadSessions]);



  return (
    <div
      // data-testid: a double-blink drive reads this node's identity to assert the
      // panel is NOT remounted on an in-app document switch.
      data-testid="chat-panel-root"
      className="flex flex-col h-full relative"
      {...dragHandlers}
    >
      {/* WHY the wrapper: while the child run view is open, the parent's
          header, list and composer stay MOUNTED underneath it (back returns
          to the list exactly where it was) and go inert — hidden from focus
          and from assistive tech, so Tab never reaches the covered composer.
          WHY isolate while covered: the composer's row resizer (.resizer-v, z 14)
          outranks the view's z-10 and drew its line across the run; the wrapper's
          own stacking context keeps everything inside it under the view. */}
      <div className={`flex flex-col flex-1 min-h-0${childView !== null ? ' isolate' : ''}`} inert={childView !== null}>
        <ChatHeader />
        <ChatClarifyPopover />
        <MessageList />
        {/* No model for this user ⇒ nothing to send to: the whole composer (persona,
            input, auto-send, mic) gives way to the notice. History stays readable. */}
        {chatUnavailable ? <ChatUnavailableNotice /> : <ChatInput />}
      </div>
      {childView && <ChildRunView key={childView.childId} />}
      {isDragging && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-bg/60 border-2 border-dashed border-accent pointer-events-none">
          <span className="text-text-muted text-sm">{t('dropImagesHere')}</span>
        </div>
      )}
    </div>
  );
}
