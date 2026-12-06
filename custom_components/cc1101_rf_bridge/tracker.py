"""Time-based position estimate for a blind (pure Python, injectable clock).

Position is 0..100 with 100 = fully open, matching Home Assistant's convention.
``None`` means unknown (until the blind has run to an end stop).
"""

from __future__ import annotations


class PositionTracker:
    def __init__(self, travel_up: float, travel_down: float, position: float | None = None) -> None:
        self.travel_up = max(travel_up, 0.1)
        self.travel_down = max(travel_down, 0.1)
        self._position = position
        self._direction = 0  # +1 opening, -1 closing, 0 idle
        self._since = 0.0

    @property
    def direction(self) -> int:
        return self._direction

    def _rate(self, direction: int) -> float:
        """Percent per second."""
        return 100.0 / (self.travel_up if direction > 0 else self.travel_down)

    def position_at(self, now: float) -> float | None:
        if self._position is None:
            return None
        if self._direction == 0:
            return self._position
        moved = (now - self._since) * self._rate(self._direction) * self._direction
        return min(100.0, max(0.0, self._position + moved))

    def reached_end(self, now: float) -> bool:
        """True when a move has run long enough to hit an end stop."""
        if self._direction == 0:
            return False
        if self._position is None:
            travel = self.travel_up if self._direction > 0 else self.travel_down
            return now - self._since >= travel
        pos = self.position_at(now)
        return pos is not None and (pos >= 100.0 if self._direction > 0 else pos <= 0.0)

    def start(self, direction: int, now: float) -> None:
        """Begin moving up (+1) or down (-1), settling any move in progress first."""
        self._settle(now)
        self._direction = 1 if direction > 0 else -1
        self._since = now

    def stop(self, now: float) -> float | None:
        self._settle(now)
        return self._position

    def _settle(self, now: float) -> None:
        if self._direction == 0:
            return
        if self._position is None:
            if self.reached_end(now):
                self._position = 100.0 if self._direction > 0 else 0.0
        else:
            self._position = self.position_at(now)
        self._direction = 0

    def seconds_to(self, target: float, now: float) -> float | None:
        """Seconds a move from the current position needs to reach ``target``."""
        pos = self.position_at(now)
        if pos is None:
            return None
        direction = 1 if target > pos else -1
        return abs(target - pos) / self._rate(direction)
