"""Event loop stall detector (2026-11-05).

The IPC server, the workers and discovery share one asyncio loop, so any synchronous stretch (a slow
query, a burst of window reloads, code-only evaluations) blocks the host's 3 s health check and the
window shows "The agent is not responding". 0.3.24 fixed one cause; a stall with no evaluation running
was still unexplained. This names the blocking code instead of guessing: a task on the loop touches a
timestamp every BEAT_S, and a thread outside the loop samples the loop thread's stack while that
timestamp is older than THRESHOLD_S. When the loop comes back it logs one `event_loop_blocked` line
with how long it was blocked and the first and last stacks sampled: code locations only (file, line,
function), never local values, so nothing personal reaches the log. A block that passes STILL_S is
also logged once while it lasts (`event_loop_still_blocked`), in case it never ends.

Alternative not taken: asyncio debug mode's slow-callback warning. It reports only the task's name,
not where inside it the time went, and debug mode slows every callback.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time
import traceback

from jobforge_agent import logs

BEAT_S = 0.25
THRESHOLD_S = 1.5
STILL_S = 10.0  # a block this long is also logged while it lasts, in case it never ends
FRAMES = 12


def _stack(thread_id: int) -> list[str]:
    frame = sys._current_frames().get(thread_id)
    if frame is None:
        return []
    out = []
    for fs in traceback.extract_stack(frame)[-FRAMES:]:
        path = fs.filename.replace("\\", "/")
        for marker in ("/site-packages/", "/jobforge_agent/", "/Lib/"):
            if marker in path:
                path = path.split(marker, 1)[1]
                break
        out.append(f"{path}:{fs.lineno} {fs.name}")
    return out


class LoopWatch:
    def __init__(self, threshold_s: float = THRESHOLD_S, beat_s: float = BEAT_S):
        self.threshold_s = threshold_s
        self.beat_s = beat_s
        self.log = logs.get("loopwatch")
        self.last_beat = time.monotonic()
        self.blocked_max_s = 0.0  # longest block seen this run (health)
        self._stop = threading.Event()
        self._loop_thread: int | None = None
        self._thread: threading.Thread | None = None

    async def beat(self, stop: asyncio.Event) -> None:
        """Runs on the loop; also starts the sampling thread, which needs the loop's thread id."""
        self._loop_thread = threading.get_ident()
        self.last_beat = time.monotonic()
        self._thread = threading.Thread(target=self._watch, name="loopwatch", daemon=True)
        self._thread.start()
        try:
            while not stop.is_set():
                self.last_beat = time.monotonic()
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.beat_s)
                except TimeoutError:
                    pass
        finally:
            self._stop.set()

    def _watch(self) -> None:
        first: list[str] | None = None
        last: list[str] = []
        started = 0.0
        told = False
        while not self._stop.wait(self.beat_s / 2):
            beat = self.last_beat
            lag = time.monotonic() - beat
            if lag > self.threshold_s:
                if first is None:
                    first, started = _stack(self._loop_thread), beat
                last = _stack(self._loop_thread)
                if lag > STILL_S and not told:
                    told = True
                    self.log.warning("event_loop_still_blocked", seconds=round(lag, 2), stack=last)
            elif first is not None:
                # The loop came back: the block lasted from the last beat before it to the first beat after.
                seconds = round(beat - started, 2)
                self.blocked_max_s = max(self.blocked_max_s, seconds)
                self.log.warning("event_loop_blocked", seconds=seconds, stack_first=first,
                                 stack_last=last if last != first else None)
                first, told = None, False
