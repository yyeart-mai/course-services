import time
from enum import Enum


class State(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(self, failure_threshold: int, recovery_seconds: float) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_seconds = recovery_seconds
        self.state = State.CLOSED
        self.failures = 0
        self.opened_at = 0.0
        self.generation = 0
        self.probe_in_flight = False

    def try_acquire(self) -> int | None:
        if self.state == State.OPEN:
            if time.monotonic() - self.opened_at < self.recovery_seconds:
                return None

            self.state = State.HALF_OPEN

        if self.state == State.HALF_OPEN:
            if self.probe_in_flight:
                return None

            self.probe_in_flight = True

        return self.generation

    def record_success(self, generation: int) -> None:
        if generation != self.generation:
            return

        self.state = State.CLOSED
        self.failures = 0
        self.probe_in_flight = False

    def record_failure(self, generation: int) -> None:
        if generation != self.generation:
            return

        self.failures += 1

        if self.state == State.HALF_OPEN or self.failures >= self.failure_threshold:
            self.state = State.OPEN
            self.opened_at = time.monotonic()
            self.generation += 1
            self.probe_in_flight = False

    def release(self, generation: int) -> None:
        if generation == self.generation and self.state == State.HALF_OPEN:
            self.probe_in_flight = False
