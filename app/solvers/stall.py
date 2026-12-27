"""Stop a tidying-up search that has stopped finding anything better, instead of letting it run out its whole time budget.

The budget stays the upper limit. "Stopped finding" means: nothing better for at least `quiet` seconds and for at least `share` of
the time searched so far, so a search that is still improving now and then is left alone. `cap`, when given, also stops after
that many seconds once there is an answer. Not used for repeatable (one-worker)
runs: stopping by the clock would make two runs differ. TT_STALL=0 switches it off.
"""
from __future__ import annotations

import os
import threading
import time


class Stall:
    def __init__(self, solver, quiet: float = 15.0, share: float = 0.5, enabled: bool = True, cap: float = 0.0):
        self.solver, self.quiet, self.share, self.cap = solver, quiet, share, cap
        self.enabled = enabled and os.environ.get("TT_STALL", "1") != "0"
        self.last = None            # time of the newest better answer; nothing is stopped before there is one
        self.stopped = False
        self._done = threading.Event()

    def better(self) -> None:
        self.last = time.time()

    def due(self, t0: float, now: float) -> bool:
        if self.last is None:
            return False
        return bool(self.cap) and now - t0 >= self.cap or now - self.last >= max(self.quiet, self.share * (now - t0))

    def __enter__(self):
        if self.enabled:
            threading.Thread(target=self._watch, args=(time.time(),), daemon=True).start()
        return self

    def _watch(self, t0: float) -> None:
        while not self._done.wait(0.25):
            if self.due(t0, time.time()):
                self.stopped = True
                self.solver.stop_search()     # asked again every tick: a request made before solve() started would be lost

    def __exit__(self, *exc) -> None:
        self._done.set()
