/** The one sign-out path: ends the server session, then drops the previous user's client state. */
import { apiClient } from '../api/client';
import { resetEditorHost } from '../components/editor/editor-host';
import { useAppStore } from './app-store';

/**
 * Sign out. Returns false when the server did not confirm it; the caller shows the refusal.
 *
 * INVARIANT(security): client state is cleared only after the server confirmed the logout.
 * Why: the session cookie is httpOnly, so after a refusal it is still valid — a sign-in page
 * over it would hand the account to the next person at a shared machine.
 */
export async function logout(): Promise<boolean> {
  try {
    await apiClient.post('/auth/logout', {});
  } catch (err) {
    console.error('Logout was not confirmed by the server:', err);
    return false;
  }
  resetEditorHost({ scope: 'user' });
  // setCurrentUser(null) keeps its internal clearLastSavedBlobs() as an idempotent
  // safety net for direct callers (e.g. app-store.test) that bypass this logout path.
  useAppStore.getState().setCurrentUser(null);
  return true;
}
