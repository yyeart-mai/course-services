from unittest.mock import Mock

import pytest

from src.checker import circuit_breaker
from src.checker.circuit_breaker import CircuitBreaker, State

pytestmark = pytest.mark.unit


@pytest.fixture
def clock(monkeypatch):
    clock = Mock()
    clock.monotonic.return_value = 100.0
    monkeypatch.setattr(circuit_breaker, "time", clock)
    return clock


@pytest.fixture
def breaker(clock):
    return CircuitBreaker(failure_threshold=2, recovery_seconds=10)


@pytest.fixture
def open_breaker(breaker):
    generation = breaker.try_acquire()
    assert generation is not None
    breaker.record_failure(generation)
    breaker.record_failure(generation)
    assert breaker.state == State.OPEN
    return breaker


def test_failure_below_threshold_keeps_circuit_closed(breaker):
    generation = breaker.try_acquire()
    assert generation is not None
    breaker.record_failure(generation)

    assert breaker.state == State.CLOSED
    assert breaker.try_acquire() is not None


def test_reaching_failure_threshold_opens_circuit(open_breaker):
    assert open_breaker.try_acquire() is None


def test_success_resets_consecutive_failures(breaker):
    generation = breaker.try_acquire()
    assert generation is not None
    breaker.record_failure(generation)
    breaker.record_success(generation)
    breaker.record_failure(generation)

    assert breaker.state == State.CLOSED
    assert breaker.failures == 1


def test_only_one_probe_allowed_after_recovery_interval(open_breaker, clock):
    clock.monotonic.return_value = 109.9
    assert open_breaker.try_acquire() is None

    clock.monotonic.return_value = 110.0
    assert open_breaker.try_acquire() is not None
    assert open_breaker.state == State.HALF_OPEN
    assert open_breaker.try_acquire() is None


def test_successful_probe_closes_circuit(open_breaker, clock):
    clock.monotonic.return_value = 110.0
    generation = open_breaker.try_acquire()
    assert generation is not None

    open_breaker.record_success(generation)

    assert open_breaker.state == State.CLOSED
    assert open_breaker.failures == 0
    assert open_breaker.try_acquire() is not None


def test_failed_probe_reopens_circuit(open_breaker, clock):
    clock.monotonic.return_value = 110.0
    generation = open_breaker.try_acquire()
    assert generation is not None

    open_breaker.record_failure(generation)

    assert open_breaker.state == State.OPEN
    assert open_breaker.try_acquire() is None


def test_stale_success_does_not_close_open_circuit(breaker):
    generation = breaker.try_acquire()
    assert generation is not None
    breaker.record_failure(generation)
    breaker.record_failure(generation)

    breaker.record_success(generation)

    assert breaker.state == State.OPEN


def test_released_probe_allows_another_probe(open_breaker, clock):
    clock.monotonic.return_value = 110.0
    generation = open_breaker.try_acquire()
    assert generation is not None

    open_breaker.release(generation)

    assert open_breaker.try_acquire() == generation
