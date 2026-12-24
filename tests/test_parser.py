import os
import sys
import time
from unittest.mock import patch

import pytest
from conftest import DATA

from boattracker.tracker import alarm, gt02a
from boattracker.tracker.point import BoatPosData, Path, ts2dt

alarm.enable = False
t = time.process_time()

## The check_time budgets below count this process's CPU time, not wall clock, so waiting
## for a busy CPU does not use them up.  A shared or throttled core also computes slower,
## by 2.7x at load average 12, so an exceeded budget is stretched by slowdown(), and a note
## printed.  That takes the smallest of several samples from before and after the measured
## block, to err towards failing: a busy machine can still fail a budget.  They are
## asserted by default on purpose: if the parser gets slower, that should surface soon
## rather than quietly.  Set TRACKER_NOPERF=1 to downgrade them to warnings - the overrun
## is still printed, so it does not go under the radar.
##
## Measured headroom (wall clock on an idle machine, 2026-08-15): data.split() 11.1-11.7s against 30s,
## the every-16-points budget of 0.8s peaks at 0.40s, and the big_processes budget of
## 8s at 0.54s.  The peaks are single process_point calls at stop transitions, where
## MooringPath.extend replays a whole accumulated near-position batch and each replayed
## point costs a geodesic distance calculation (~205us).  See "Why test_parser.py is
## slow" in TODO.md.
##
## `t` is module-global, so a budget measures the CPU time since the *previous* check_time
## anywhere in the file - which across tests means it also measures whatever test ran in
## between.  Call mark() to start a measurement rather than inheriting one.
NOPERF = bool(os.environ.get('TRACKER_NOPERF'))

## CPU seconds for reference_loop() on the machine the budgets were measured on,
## when nearly idle.  Measured 2026-12-24.
REFERENCE_LOOP = 0.0011

## Taken only when a budget is exceeded; about 0.1 s, to outlast a momentary slow spell.
SAMPLES_AFTER = 100

samples_before = []


@pytest.fixture(autouse=True)
def in_a_scratch_directory(monkeypatch, tmp_path):
    """Keep the parser's exports out of the working tree.

    `big_processes()` and `create_summary()` write the GPX, JSON and log exports to the
    *current* directory - 29 files per run of this module. That is right for the daemon,
    which is meant to leave its captain's-log exports where it was started, and wrong for
    a test: they landed in the repository root, which is most of what `.gitignore` was
    listing. The ignore entries stay, because the daemon still does it.
    """
    monkeypatch.chdir(tmp_path)


def reference_loop():
    """CPU seconds for a fixed piece of work that has nothing to do with the parser."""
    start = time.process_time()
    x = 0.0
    for i in range(10000):
        x += (i * 1.0001) % 7
    return time.process_time() - start


def mark():
    """Start a fresh measurement, so the next check_time() bounds only what follows."""
    global t, samples_before
    samples_before = [reference_loop() for _ in range(3)]
    t = time.process_time()


def slowdown():
    """How many times slower than normal the CPU ran around the measured block, at least 1.

    The smallest sample counts: one slow moment must not excuse a slow parser.
    """
    samples = samples_before + [reference_loop() for _ in range(SAMPLES_AFTER)]
    return max(1.0, min(samples) / REFERENCE_LOOP)


def check_time(acceptable=3, what="step"):
    elapsed = time.process_time() - t
    factor = 1.0 if elapsed < acceptable else slowdown()
    mark()
    if elapsed < acceptable:
        return
    msg = f"{what} took {elapsed:.2f}s of CPU, budget is {acceptable}s"
    if elapsed < acceptable * factor:
        print(f"PERF NOTE: {msg} (accepted, the CPU is {factor:.1f}x slower than normal)")
        return
    if NOPERF:
        print(f"PERF WARNING: {msg} (ignored, TRACKER_NOPERF is set)")
        return
    raise AssertionError(f"{msg}.  Set TRACKER_NOPERF=1 to ignore the CPU-time budgets.")

## data contains around 15 hours of tracking.
## it should take less than 8 seconds to load
data = gt02a.read_file(str(DATA / 'test_data.raw'))
check_time(8, "loading test_data.raw")

def spin(seconds):
    start = time.process_time()
    while time.process_time() - start < seconds:
        pass


def test_a_budget_ignores_time_spent_waiting(monkeypatch):
    ## Waiting for a CPU that something else is using looks just like this to the test.
    monkeypatch.setattr(sys.modules[__name__], 'NOPERF', False)
    monkeypatch.setattr(sys.modules[__name__], 'slowdown', lambda: 1.0)
    mark()
    time.sleep(0.3)
    check_time(0.2, "sleeping")


def test_a_budget_catches_time_spent_computing(monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], 'NOPERF', False)
    monkeypatch.setattr(sys.modules[__name__], 'slowdown', lambda: 1.0)
    mark()
    spin(0.05)
    with pytest.raises(AssertionError, match='budget is 0.04s'):
        check_time(0.04, "spinning")


def test_a_budget_stretches_when_the_cpu_is_slow(monkeypatch, capsys):
    monkeypatch.setattr(sys.modules[__name__], 'NOPERF', False)
    monkeypatch.setattr(sys.modules[__name__], 'slowdown', lambda: 100.0)
    mark()
    spin(0.05)
    check_time(0.04, "spinning")
    assert 'PERF NOTE: spinning took' in capsys.readouterr().out


@pytest.mark.parametrize(('before', 'after', 'expected'), [
    ([3, 3, 3], [3] * SAMPLES_AFTER, 3),           # slow throughout
    ([3, 1, 3], [3] * SAMPLES_AFTER, 1),           # one normal sample before the block
    ([3, 3, 3], [3] * (SAMPLES_AFTER - 1) + [1], 1),      # ... or after it
    ([.5, .5, .5], [.5] * SAMPLES_AFTER, 1),       # a fast CPU does not shrink the budget
])
def test_only_a_consistently_slow_cpu_counts(monkeypatch, before, after, expected):
    module = sys.modules[__name__]
    samples = iter([n * REFERENCE_LOOP for n in before + after])
    monkeypatch.setattr(module, 'samples_before', [])
    monkeypatch.setattr(module, 'reference_loop', lambda: next(samples))
    mark()
    assert slowdown() == pytest.approx(expected)


@patch('boattracker.tracker.point.alarm')
@patch('boattracker.tracker.point.now')
def test_anchor_alarm(now, alarm):
    def assert_alarm(critical=True):
        assert alarm.call_count == 1
        assert alarm.call_args[0][1] in {True: (2,), False: (0,1)}[critical]
        ## Assigning call_count/call_args by hand stopped working in python
        ## 3.12 - the mock now recomputes call_count from call_args_list on
        ## every call, so the manual zeroing was silently overwritten.
        alarm.reset_mock()

    def check_anchorage(series, critical):
        now.return_value = ts2dt(series.all_points[-1].ts)
        series._process_anchorage()
        assert_alarm(critical)

    moored_safely = Path([d for d in data if d.ts < '2023-12-30T2030']).split()
    departed_mooring = Path([d for d in data if d.ts < '2023-12-30T2044']).split()
    anchored_safely = Path([d for d in data if d.ts < '2023-12-31T12359']).split()
    drifting = Path([d for d in data if d.ts < '2023-12-31T1052']).split()

    assert drifting.mode == 'sailing'
    assert departed_mooring.mode == 'sailing'
    assert anchored_safely.mode == 'mooring'
    assert moored_safely.mode == 'mooring'

    check_anchorage(moored_safely, False)
    check_anchorage(anchored_safely, False)
    check_anchorage(departed_mooring, True)
    check_anchorage(drifting, True)

    drifting.big_processes()
    anchored_safely.big_processes()
    moored_safely.big_processes()
    departed_mooring.big_processes()
    sailing_summary = drifting.create_summary()
    mooring_summary = anchored_safely.create_summary()
    for series in (moored_safely, departed_mooring, anchored_safely, drifting):
        assert series.redux_points[0].ts.startswith('2023-12-30')

@patch('boattracker.tracker.point.BoatPosData.max_redux_points', 100)
def test_parse_blobs_and_split():
    assert(len(data)>1024)
    ## without this the 30s budget below also covers whatever test ran before this one
    mark()
    my_journey = data.split()
    check_time(30, "data.split() over the whole recording")

    ## The redux point series should not be longer than 100 points.
    assert len(my_journey.redux_points)<=100
    ## The redux should reduce harder the older the data is.  Without redix the midpoint is 2023-12-31T104941.
    mid=len(my_journey.redux_points)//2
    assert my_journey.redux_points[mid].ts > '2024'

    ## moored in cavtat for four hours
    assert my_journey.stop_data[0]['time_moored'].total_seconds()//3600 == 4
    assert my_journey.stop_data[0]['stop_type'] == 'mooring'
    assert len(my_journey.stop_data[0]['mooring_positions']) < 10
    assert len(my_journey.stop_data[0]['sailing_positions']) > 10
    assert my_journey.stop_data[0]['arrival'].startswith('2023-12-30T162')
    assert my_journey.stop_data[0]['departure'].startswith('2023-12-30T204')

    ## Anchored up right outside cavtat for 14 hours
    assert my_journey.stop_data[1]['total_sailed_distance']<1000
    assert my_journey.stop_data[1]['total_sailing_time'].total_seconds()<1800
    assert my_journey.stop_data[1]['stop_type'] == 'anchorage'
    assert my_journey.stop_data[1]['time_moored'].total_seconds()//3600 == 14

    ## Moored up again, for almost 8 hours
    assert my_journey.stop_data[2]['total_sailed_distance']<1000
    assert my_journey.stop_data[2]['total_sailing_time'].total_seconds()<1800
    assert my_journey.stop_data[2]['stop_type'] == 'mooring'
    assert (my_journey.stop_data[2]['time_moored'].total_seconds()+600)//3600 == 8

    assert (my_journey.stop_data[-1]['arrival'].startswith('2024-01-01T030') or my_journey.stop_data[-1]['arrival'].startswith('2024-01-01T03'))
    assert (my_journey.mode == 'mooring')

    check_time(0.3, "the assertions on the split journey")
    b2 = BoatPosData()

    ## data contains 12725 points.  It will unfortunately take significant time to churn one and one point
    for i in range(0, len(data)):
        b2.process_point(data[i])
        if not i%16:
            check_time(0.8, f"16 process_point calls up to i={i}")
        if not i%4000 or not i%4003:
            b2.big_processes(force=True)
            check_time(8, f"big_processes(force=True) at i={i}")

    assert len(b2.all_points) == len(my_journey.all_points)
    assert len(b2.stop_data) == len(my_journey.stop_data)

    my_journey.big_processes(force = True)
    b2.big_processes(force=True)

    summary1 = b2.create_summary()
    summary2 = my_journey.create_summary()
    summary1.pop('last_big_calc_time')
    summary2.pop('last_big_calc_time')

    assert(summary1 == summary2)
