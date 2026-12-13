"""Keeping YouTube happy on long runs.

YouTube rate limits a signed-in session that downloads too fast, and once it
does every request fails for up to an hour. The Gate spaces downloads out and,
when a rate limit error shows up, pauses every worker at once, waits, and lets
them carry on. After a few pauses in one run it gives up, and the songs that
are left are saved for `tunevault retry` instead of being burned as failures.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable

RATE_LIMIT = (
    "rate-limited", "rate limited", "rate limit", "too many requests", "http error 429",
)
UNAVAILABLE = (
    "private video", "video unavailable", "video is unavailable", "this video is not available",
    "has been removed", "no longer available", "music premium members",
    "sign in to confirm your age", "inappropriate for some users", "not available in your country",
    "account associated with this video has been terminated", "members-only", "join this channel",
    "requested format is not available",
)
NETWORK = (
    "failed to resolve", "getaddrinfo", "name resolution", "timed out", "timeout",
    "connection reset", "connection aborted", "remote end closed", "unable to download api page",
    "network is unreachable", "temporary failure",
)


def classify(message: str) -> str:
    """'rate-limit', 'unavailable', 'network' or 'other' for a yt-dlp error."""
    low = message.lower()
    if any(s in low for s in RATE_LIMIT):
        return "rate-limit"
    if any(s in low for s in UNAVAILABLE):
        return "unavailable"
    if any(s in low for s in NETWORK):
        return "network"
    return "other"


class Gate:
    """Spaces out downloads across all threads and pauses them on a rate limit.

    delay       seconds between the start of two downloads (with up to 50% jitter)
    pause       minutes to wait after the first rate limit; doubles each time
    max_pauses  rate limits to sit out in one run before giving up
    """

    MAX_DELAY = 30.0

    def __init__(self, delay: float = 3.0, pause: float = 10.0, max_pauses: int = 4,
                 cancel: threading.Event | None = None,
                 on_notice: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.delay = max(0.0, float(delay))
        self.pause = max(0.0, float(pause)) * 60
        self.max_pauses = max(0, int(max_pauses))
        self.cancel = cancel or threading.Event()
        self.on_notice = on_notice
        self.clock = clock
        self.pauses = 0
        self.gave_up = False
        self._next = 0.0
        self._paused_until = 0.0
        self._lock = threading.Lock()

    def wait_turn(self) -> bool:
        """Block until this thread may start a download. False if cancelled."""
        while True:
            with self._lock:
                now = self.clock()
                if now < self._paused_until:
                    wait, slot = self._paused_until - now, False
                else:
                    start = max(now, self._next)
                    self._next = start + self.delay * random.uniform(1.0, 1.5)
                    wait, slot = start - now, True
            if wait > 0 and self.cancel.wait(wait):
                return False
            if self.cancel.is_set():
                return False
            if slot and self.clock() >= self._paused_until:
                return True

    def rate_limited(self) -> bool:
        """Report a rate limit. True: wait (handled by wait_turn) and try again.
        False: out of pauses for this run, so save the song for later."""
        with self._lock:
            if self.gave_up:
                return False
            now = self.clock()
            if now < self._paused_until:
                return True  # another thread already started the pause
            if self.pauses >= self.max_pauses:
                self.gave_up = True
                msg = (f"YouTube is still rate limiting after {self.pauses} pause(s). Stopping "
                       "downloads; the rest are saved for `tunevault retry`.")
            else:
                wait = min(self.pause * 2 ** self.pauses, 60 * 60)
                self.pauses += 1
                self._paused_until = now + wait
                self.delay = min(max(self.delay * 2, 2.0), self.MAX_DELAY)
                resume = time.strftime("%H:%M", time.localtime(time.time() + wait))
                msg = (f"YouTube rate limited this session. Pausing {wait / 60:.0f} min "
                       f"(until about {resume}), then going on with {self.delay:.0f}s "
                       "between downloads.")
        if self.on_notice:
            self.on_notice(msg)
        return not self.gave_up
