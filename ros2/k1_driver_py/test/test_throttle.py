import pytest

from k1_driver_py.throttle import CommandThrottle


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_first_command_goes_out_immediately():
    throttle = CommandThrottle(0.05, Clock())
    assert throttle.submit([1.0]) == [1.0]
    assert throttle.poll() is None


def test_commands_within_the_interval_are_held_and_only_the_newest_is_sent():
    clock = Clock()
    throttle = CommandThrottle(0.05, clock)
    assert throttle.submit([0.0]) == [0.0]
    clock.t += 0.02
    assert throttle.submit([0.1]) is None
    clock.t += 0.02
    assert throttle.submit([0.2]) is None
    assert throttle.poll() is None              # still inside the interval
    clock.t += 0.02
    assert throttle.poll() == [0.2]             # [0.1] was dropped, not queued
    assert throttle.poll() is None


def test_rate_never_exceeds_the_cap_under_a_fast_stream():
    clock = Clock()
    throttle = CommandThrottle(0.05, clock)
    sent = []
    for i in range(100):                        # 1 s of 100 Hz commands, polled at the same rate
        clock.t += 0.01
        for out in (throttle.submit(i), throttle.poll()):
            if out is not None:
                sent.append((clock.t, out))
    gaps = [b[0] - a[0] for a, b in zip(sent, sent[1:])]
    assert min(gaps) >= 0.05 - 1e-9
    assert len(sent) <= 21
    assert sent[-1][1] >= 95                    # the newest command still gets through


def test_a_command_after_a_quiet_period_is_not_delayed():
    clock = Clock()
    throttle = CommandThrottle(0.05, clock)
    throttle.submit([0.0])
    clock.t += 1.0
    assert throttle.submit([1.0]) == [1.0]


def test_clear_drops_the_held_command():
    clock = Clock()
    throttle = CommandThrottle(0.05, clock)
    throttle.submit([0.0])
    throttle.submit([1.0])
    throttle.clear()
    clock.t += 0.1
    assert throttle.poll() is None


def test_zero_interval_passes_everything_through():
    throttle = CommandThrottle(0.0, Clock())
    assert throttle.submit([0.0]) == [0.0]
    assert throttle.submit([1.0]) == [1.0]


def test_negative_interval_is_rejected():
    with pytest.raises(ValueError):
        CommandThrottle(-0.01)
