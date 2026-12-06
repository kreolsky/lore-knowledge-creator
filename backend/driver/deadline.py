"""The whole-turn deadline — `_HoldPausedDeadline`, progress-extended and paused while a hold or a disconnect stands.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).

# ARCH: the progress-extended, hold-paused whole-turn deadline
# (`_HoldPausedDeadline`) is the ONLY thing that bounds a silent turn — the
# driver's followup runner runs a turn to its end autonomously and nothing
# driver-side caps it. Every frame re-arms the no-progress budget, a
# verdict-ask hold pauses it, a settled tool/result resumes it, and a WS
# DISCONNECT pauses it too (an unobservable channel must not kill a turn that
# may be alive — the TURN_HOLD_MAX_S grant cap still bounds the total pause,
# so a flapping connection cannot extend a turn forever). A breach is the
# explicit error frame + abnormal persist + turn_timeout telemetry + a
# best-effort POST /stop (feeding the plugin's ONE cancel arm).
"""
import time


class _HoldPausedDeadline:
    """The whole-turn deadline, paused while a mid-turn approval hold awaits
    the user and extended by progress (ARCH: progress-extended hold-paused
    deadline).

    It is the ONLY thing that bounds a silent turn: the driver's followup
    runner runs a turn to its end autonomously and nothing driver-side caps it.

    Two budgets, both measured in non-held wall time and both armed at turn
    start:
    - `no_progress_s` (TURN_PROGRESS_GRACE_S): the silence budget. Armed once
      at start, then re-armed by every real driver frame (`note_progress`) to
      `now + no_progress_s` — a turn that is demonstrably alive is never
      killed by the wall clock; only a silent one dies, one grace window after
      its last frame.
    - `wall_s` (TURN_MAX_WALL_S): the absolute ceiling. The re-arm is clamped
      so the deadline can never pass `now + wall_s` from turn start — even a
      turn that never stops emitting frames breaches at the wall, which is
      what keeps the emergency stop alive under steady progress.

    The pause grant is AGGREGATE per turn and capped at `pause_cap_s`
    (TURN_HOLD_MAX_S): one long hold and several sequential holds draw from the
    SAME grant, so a hold can never outlive the cap. Held time is excluded
    from BOTH budgets — the grant moves the deadline and the wall together — so
    the wall-clock worst case of a turn is `wall_s + pause_cap_s`, never
    unbounded, even when a hold's resolution frame never arrives (past the cap
    both budgets keep ticking and the breach fires).
    """

    def __init__(
        self, no_progress_s: float, wall_s: float, pause_cap_s: float,
    ) -> None:
        now = time.monotonic()
        # The budgets as DURATIONS (public): the breach wording reports the
        # same numbers the deadline enforces — read off the object, never
        # re-resolved from settings (a mid-turn override must not rewrite the
        # wording of a deadline that still runs on the old numbers).
        self.no_progress_s = no_progress_s
        self.wall_s = wall_s
        self.pause_cap_s = pause_cap_s
        self._deadline = now + no_progress_s
        self._wall = now + wall_s
        self._pause_started: float | None = None
        self._pause_granted = 0.0

    def note_progress(self) -> None:
        """A real driver frame arrived: re-arm the silence budget to
        `now + no_progress_s`, clamped at the absolute wall."""
        now = time.monotonic()
        self._deadline = min(
            max(self._deadline, now + self.no_progress_s), self._wall,
        )

    def breached_budget(self) -> str:
        """Which budget fired at a breach: "wall" when steady progress pushed
        the deadline onto the absolute ceiling (a productive runaway — the
        endless-tool-loop class), "grace" when silence outlived the
        no-progress window (a wedged driver). Only meaningful once
        remaining() <= 0."""
        return "wall" if self._deadline >= self._wall else "grace"

    def pause(self) -> None:
        if self._pause_started is None:
            self._pause_started = time.monotonic()

    def resume(self) -> None:
        if self._pause_started is None:
            return
        held = time.monotonic() - self._pause_started
        self._pause_started = None
        grant = min(held, self.pause_cap_s - self._pause_granted)
        if grant > 0:
            self._pause_granted += grant
            self._deadline += grant
            self._wall += grant

    def remaining(self) -> float:
        now = time.monotonic()
        if self._pause_started is None:
            return min(self._deadline, self._wall) - now
        # Mid-hold: the eventual grant is at most the cap headroom; held time
        # beyond that already burns both budgets (the cap is exhausted).
        held = now - self._pause_started
        grant_available = max(0.0, self.pause_cap_s - self._pause_granted)
        return min(self._deadline, self._wall) + min(held, grant_available) - now
