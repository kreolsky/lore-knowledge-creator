/** The chat panel's top bar — the one strip ChatHeader and the subagent run
 * view (ChildRunView) both draw, so the two never drift apart. */
import type { ReactNode } from 'react';
import { useUIStore, selectChatMode } from '../../../store/ui-store';

/** The bar's surface follows the column it sits in: chat mode's centre column
 * is `bg`, the side panel is `surface` (.right-panel). `chatSurface` is the
 * same rule for a whole layer drawn over the chat. */
export function chatSurface(chatMode: boolean): string {
  return chatMode ? 'bg-bg' : 'bg-surface';
}

export function ChatBar({ gap = 1, children }: { gap?: 1 | 2; children: ReactNode }) {
  const chatMode = useUIStore(selectChatMode);
  return (
    <div className={`flex items-center ${gap === 2 ? 'gap-2' : 'gap-1'} px-3 py-1 border-b border-border ${chatSurface(chatMode)} min-h-[40px]`}>
      {children}
    </div>
  );
}
