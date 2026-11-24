"""
Caps how often arm targets go to the K1's controller board. No ROS imports, so it can be unit tested.

The board can't keep up with a 0 ms move target every 20 ms (50 Hz). It queues the targets and stops sending
servo state reports while it works through them, and sometimes it replays stale queued targets after the
stream ends, driving the arm back to a point it already passed. Measured on the real arm: at 50 Hz, 2 of 4
ramps replayed and reports went silent for over a second; at 20 Hz, none of 5 did and reports kept coming.

So the driver sends at most one target per `min_interval`. A target that arrives sooner is held, and only
the newest held target is sent once the interval has passed: intermediate ones are dropped, never queued.
"""
import time


class CommandThrottle:

    def __init__(self, min_interval: float, clock=time.monotonic):
        if min_interval < 0.0:
            raise ValueError(f"min_interval must be >= 0, got {min_interval}")
        self.min_interval = min_interval
        self.clock = clock
        self._last_sent: float | None = None
        self._pending = None

    def submit(self, command):
        """Returns the command if it may be sent now, else holds it (replacing any held one) and returns None."""
        now = self.clock()
        if self._last_sent is None or now - self._last_sent >= self.min_interval:
            self._last_sent = now
            self._pending = None
            return command
        self._pending = command
        return None

    def poll(self):
        """Returns the held command once the interval has passed (call it periodically), else None."""
        if self._pending is None:
            return None
        now = self.clock()
        if now - self._last_sent < self.min_interval:
            return None
        command, self._pending = self._pending, None
        self._last_sent = now
        return command

    def clear(self):
        """Drops any held command (e.g. when the motors are released)."""
        self._pending = None
