"""What the live daemon's error handlers catch, and what they must let through.

The connection handler (`gt02a.Receiver.receive_blobs`) and the anchorage overrides
(`BoatPosData._process_anchorage`) used to catch with a bare `except:`. That kept the
daemon up on a dropped connection, a malformed blob or a missing override file, which is
right, but it also swallowed `KeyboardInterrupt`, `SystemExit` and asyncio's
`CancelledError`: a cancelled connection task reported success, and an interrupt during an
override read was taken for "no override". These pin both halves.
"""

import asyncio
from unittest.mock import patch

import pytest

from boattracker.tracker import gt02a
from boattracker.tracker.point import BoatPosData

GOOD = b'(028042516052BR00210705A5856.4693N01108.6720E007.4235952123.4501000000L00000000)'


@pytest.fixture(autouse=True)
def in_a_scratch_directory(monkeypatch, tmp_path):
    """The handler appends every blob to `gpstracker.raw` in the working directory."""
    monkeypatch.chdir(tmp_path)


class Reader:
    """Hands out the given items one per `readuntil`, raising those that are exceptions."""

    def __init__(self, *items):
        self.items = list(items)

    async def readuntil(self, separator):
        item = self.items.pop(0)
        if isinstance(item, BaseException) or (
                isinstance(item, type) and issubclass(item, BaseException)):
            raise item
        return item


class Writer:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


class Positions:
    def __init__(self):
        self.points = []

    def process_point(self, point):
        self.points.append(point)


def serve(*items, positions=None):
    positions = positions or Positions()
    writer = Writer()
    asyncio.run(gt02a.Receiver(positions).receive_blobs(Reader(*items), writer))
    return positions, writer


## --- the connection handler: ordinary failures end the connection, quietly ------------

@pytest.mark.parametrize('failure', [
    asyncio.IncompleteReadError(b'', None),  # the tracker hung up
    TimeoutError(),                          # a minute of silence
    ConnectionResetError(),
])
def test_a_failed_read_closes_the_connection_and_returns(failure):
    positions, writer = serve(GOOD, failure)
    assert len(positions.points) == 1
    assert writer.closed == 1


def test_a_malformed_blob_closes_the_connection_and_returns():
    positions, writer = serve(GOOD, b'(garbage)')
    assert len(positions.points) == 1
    assert writer.closed == 1


def hangup():
    """A fresh hang-up per use: a raised exception instance carries its traceback along."""
    return asyncio.IncompleteReadError(b'', None)


NOISE = b'\x00\x17noise)'


def test_noise_as_the_first_read_is_logged_and_skipped():
    positions, writer = serve(NOISE, hangup())
    assert positions.points == []
    assert writer.closed == 1


def test_noise_before_a_fix_is_skipped_and_the_fix_processed(caplog):
    positions, writer = serve(NOISE, GOOD, hangup())
    assert len(positions.points) == 1
    assert any(r.getMessage().startswith('noise found') for r in caplog.records)
    assert writer.closed == 1


def test_noise_after_a_fix_does_not_resend_that_fix():
    positions, writer = serve(GOOD, NOISE, hangup())
    assert len(positions.points) == 1
    assert writer.closed == 1


def test_non_ascii_noise_does_not_end_the_connection():
    positions, writer = serve(b'\xff\xfe)', GOOD, hangup())
    assert len(positions.points) == 1
    assert writer.closed == 1


def test_a_failure_while_processing_a_point_propagates_and_still_closes():
    ## Only the read and the parse are guarded; a bug further down is not a hang-up and
    ## should be seen, but the socket is still closed on the way out.
    class Broken(Positions):
        def process_point(self, point):
            raise RuntimeError('boom')
    writer = Writer()
    with pytest.raises(RuntimeError, match='boom'):
        asyncio.run(gt02a.Receiver(Broken()).receive_blobs(Reader(GOOD), writer))
    assert writer.closed == 1


## --- ... and the signals get through -----------------------------------------------

@pytest.mark.parametrize('signal', [KeyboardInterrupt, SystemExit])
def test_an_interrupt_during_a_read_is_not_swallowed(signal):
    writer = Writer()
    with pytest.raises(signal):
        asyncio.run(gt02a.Receiver(Positions()).receive_blobs(Reader(signal), writer))
    assert writer.closed == 1


def test_a_cancelled_connection_reports_cancelled_and_still_closes():
    ## Server shutdown cancels the handler task. Swallowing that made the task finish as
    ## if the tracker had simply hung up.
    writer = Writer()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gt02a.Receiver(Positions()).receive_blobs(
            Reader(asyncio.CancelledError), writer))
    assert writer.closed == 1


@pytest.mark.parametrize('signal', [KeyboardInterrupt, SystemExit])
def test_an_interrupt_during_parsing_is_not_swallowed(signal):
    writer = Writer()
    with patch.object(gt02a, 'parse_blob', side_effect=signal), pytest.raises(signal):
        asyncio.run(gt02a.Receiver(Positions()).receive_blobs(Reader(GOOD), writer))
    assert writer.closed == 1


## --- the anchorage overrides ---------------------------------------------------------

def anchored(monkeypatch, tmp_path):
    monkeypatch.setenv('BOATTRACKER_STATUS_DIR', str(tmp_path))
    pos = BoatPosData()
    pos.stop_data = [{'arrival': '2024-01-01T120000', 'departure': 'NA',
                      'stop_type': 'anchoring'}]
    return pos


@patch('boattracker.tracker.point.alarm')
def test_missing_or_unparseable_overrides_fall_back(alarm, monkeypatch, tmp_path):
    pos = anchored(monkeypatch, tmp_path)
    (tmp_path / 'anchoring_expected_swing_radius').write_text('not a number\n')
    pos._process_anchorage()
    assert pos.anchor_time == '2024-01-01T120000'   # file absent: the last arrival
    assert pos.expected_swing_radius is None         # file unparseable: computed later


@patch('boattracker.tracker.point.alarm')
def test_unreadable_overrides_fall_back(alarm, monkeypatch, tmp_path):
    ## A directory where the file should be: open() raises IsADirectoryError, an OSError.
    pos = anchored(monkeypatch, tmp_path)
    (tmp_path / 'anchoring_time').mkdir()
    (tmp_path / 'anchoring_expected_swing_radius').mkdir()
    pos._process_anchorage()
    assert pos.anchor_time == '2024-01-01T120000'
    assert pos.expected_swing_radius is None


@patch('boattracker.tracker.point.alarm')
def test_no_stops_and_no_overrides_falls_back(alarm, monkeypatch, tmp_path):
    ## A fresh daemon has no stops yet; the swing-radius fallback looked at the last one
    ## regardless and died with an IndexError.
    pos = anchored(monkeypatch, tmp_path)
    pos.stop_data = []
    pos._process_anchorage()
    assert pos.expected_swing_radius is None


@patch('boattracker.tracker.point.alarm')
def test_sailing_with_no_stops_is_missing_data(alarm, monkeypatch, tmp_path):
    ## Under way before the first stop: the "probably sailing" check looked at the last
    ## stop regardless and died with an IndexError.
    pos = anchored(monkeypatch, tmp_path)
    pos.stop_data = []
    pos.mode = 'sailing'
    pos._process_anchorage()
    alarm.assert_called_once_with("Anchoring alarm is disabled, missing data", 3)


@patch('boattracker.tracker.point.alarm')
def test_the_overrides_are_read(alarm, monkeypatch, tmp_path):
    pos = anchored(monkeypatch, tmp_path)
    (tmp_path / 'anchoring_time').write_text('2024-01-01T130000\n')
    (tmp_path / 'anchoring_expected_swing_radius').write_text('42\n')
    pos._process_anchorage()
    assert pos.anchor_time == '2024-01-01T130000'
    assert pos.expected_swing_radius == 42


@pytest.mark.parametrize('which', [0, 1])
@pytest.mark.parametrize('signal', [KeyboardInterrupt, SystemExit])
@patch('boattracker.tracker.point.alarm')
def test_an_interrupt_while_reading_an_override_is_not_swallowed(
        alarm, signal, which, monkeypatch, tmp_path):
    pos = anchored(monkeypatch, tmp_path)
    effects = [FileNotFoundError(), FileNotFoundError()]
    effects[which] = signal
    with patch('builtins.open', side_effect=effects), pytest.raises(signal):
        pos._process_anchorage()
