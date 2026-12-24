/**
 * Recent main-thread activity for freeze attribution: which API response resolved and which
 * store action ran, each stamped with performance.now(). page-perf.ts reads them back for a
 * frame's or an interaction's time window.
 *
 * see SYSTEM: telemetry. Producers: api/client.ts (markEndpoint), every Zustand store
 * (trackActions). Consumer: page-perf.ts (lag-frame, slow-interaction).
 *
 * ARCH: no imports — it is reached from the entry bundle and from the api client alike.
 */

interface Mark { name: string; at: number }

// WHY a ring, not one "last" slot: the observers deliver a frame's entry after it ended,
// and a chat stream runs several actions per token meanwhile, overwriting a single slot.
const RING_SIZE = 256;

function ring(): { push(name: string): void; lastIn(start: number, end: number): string | undefined } {
  const marks: Mark[] = [];
  let next = 0;
  return {
    push(name) {
      marks[next] = { name, at: performance.now() };
      next = (next + 1) % RING_SIZE;
    },
    lastIn(start, end) {
      for (let i = 1; i <= marks.length; i++) {
        const mark = marks[(next - i + RING_SIZE) % RING_SIZE];
        if (mark.at <= end && mark.at >= start) return mark.name;
        if (mark.at < start) return undefined;
      }
      return undefined;
    },
  };
}

const endpoints = ring();
const actions = ring();

// An id segment: 8+ chars with a digit (uuid, hex id, record id). No ids leave the browser.
const ID_SEGMENT = /^(?=[^/]*\d)[^/]{8,}$/;

/** An API response was read. `GET /api/documents/abc12345?x=1` is stamped `GET /documents/:id`. */
export function markEndpoint(request: string): void {
  const path = request.split('?')[0].replace(' /api/', ' /');
  endpoints.push(path.split('/').map(seg => (ID_SEGMENT.test(seg) ? ':id' : seg)).join('/'));
}

/** The newest endpoint and store action stamped inside [start, start + duration]. */
export function activityIn(start: number, duration: number): { endpoint?: string; action?: string } {
  const end = start + duration;
  return { endpoint: endpoints.lastIn(start, end), action: actions.lastIn(start, end) };
}

// WHY skipped: getters (getActiveDocState, isShown) run inside selectors on every render, so they
// would always be the "last action" and hide the write that caused the render.
const READER = /^(get|is|has)[A-Z]/;

// WHY outermost only: setSidebarTab calls saveDeviceLayoutNow inside itself; the action a
// component invoked names the freeze, the helper it reached does not (probed on gray).
let actionDepth = 0;

/**
 * Wrap every action of a created store so a call stamps `<store>.<action>`. Run once, right
 * after `create`: the creator's own `get().x()` calls reach the wrapped functions too.
 */
export function trackActions(store: string, api: { getState(): object; setState(partial: object): void }): void {
  const wrapped: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(api.getState())) {
    if (typeof value !== 'function' || READER.test(key)) continue;
    const fn = value as (...args: unknown[]) => unknown;
    const name = `${store}.${key}`;
    wrapped[key] = (...args: unknown[]) => {
      if (actionDepth === 0) actions.push(name);
      actionDepth++;
      try { return fn(...args); } finally { actionDepth--; }
    };
  }
  api.setState(wrapped);
}
