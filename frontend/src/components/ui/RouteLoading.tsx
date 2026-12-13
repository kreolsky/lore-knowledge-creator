/** Centered spinner for a route-level frame: lazy-chunk Suspense fallbacks and route probes.
 *  WHY: React.lazy needs an explicit frame so a chunk load doesn't blank the viewport.
 *  Mirrors the EditorOfflineOverlay spinner. */

interface RouteLoadingProps {
  /** Frame classes — the full-viewport routes pass `h-dvh bg-bg text-text`. */
  className?: string;
  testId?: string;
}

export function RouteLoading({ className = 'h-full', testId }: RouteLoadingProps) {
  return (
    <div data-testid={testId} className={`flex items-center justify-center ${className}`}>
      <div className="w-6 h-6 border-2 border-text-dim border-t-transparent animate-spin" />
    </div>
  );
}
