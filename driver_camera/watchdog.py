"""Stream-stall watchdog (hub#309): a camera whose go2rtc stream has an active producer
but no new video for `stall_polls` polls is stalled. driver-camera then restarts go2rtc,
the only recovery go2rtc v1.9.15 offers for one stuck producer.
"""

from __future__ import annotations

import logging
from typing import Any

from driver_camera import go2rtc

logger = logging.getLogger(__name__)


class StallWatch:
    """Per-stream video byte counters across polls."""

    def __init__(self, stall_polls: int = 2) -> None:
        self._stall_polls = stall_polls
        # stream -> (counter, polls without growth)
        self._seen: dict[str, tuple[tuple[Any, int], int]] = {}

    def update(self, streams: dict[str, Any]) -> tuple[set[str], set[str]]:
        """(stalled, flowing) stream names. A stream with no active producer is neither."""
        stalled, flowing, seen = set(), set(), {}
        for name, stream in streams.items():
            counter = go2rtc.video_counter(stream)
            if counter is None:
                continue
            prev = self._seen.get(name)
            # Same producer and no new bytes: one more idle poll. A new producer starts fresh.
            same = prev is not None and prev[0][0] == counter[0] and counter[1] <= prev[0][1]
            idle = prev[1] + 1 if same and prev else 0
            seen[name] = (counter, idle)
            (stalled if idle >= self._stall_polls else flowing).add(name)
        self._seen = seen
        return stalled, flowing


class Restarter:
    """Decides when to restart go2rtc: at most once per `min_interval_s`, and gives up after
    `max_tries` restarts in a row that don't bring video back, until it flows again."""

    def __init__(self, min_interval_s: float = 600.0, max_tries: int = 3) -> None:
        self._min_interval_s = min_interval_s
        self._max_tries = max_tries
        self._tries = 0
        self._last: float | None = None

    def should_restart(self, stalled: set[str], flowing: set[str], now: float) -> bool:
        if not stalled:
            if flowing and self._tries:
                logger.info("Video flows again after %d go2rtc restart(s)", self._tries)
                self._tries = 0
            return False
        if self._tries >= self._max_tries:
            return False
        if self._last is not None and now - self._last < self._min_interval_s:
            return False
        self._tries += 1
        self._last = now
        if self._tries == self._max_tries:
            logger.error("Last go2rtc restart before giving up (%d in a row)", self._tries)
        return True
