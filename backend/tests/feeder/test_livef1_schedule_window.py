"""The schedule lookup keeps sessions near now and labels each one."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from f1_strategy.feeder import livef1_schedule_client as client
from f1_strategy.feeder.livef1_schedule_client import ScheduledSession


def _session(key: int, start_h: float | None, end_h: float | None) -> ScheduledSession:
    """Build a session from hours relative to now."""
    now = datetime.now(UTC)

    def at(hours: float | None) -> datetime | None:
        return None if hours is None else now + timedelta(hours=hours)

    start, end = at(start_h), at(end_h)
    return ScheduledSession(key, "Monza", "Italian Grand Prix", "Race", start, end, "unknown")


@pytest.fixture(autouse=True)
def season(monkeypatch):
    """Serve a fixed season from the cache and keep the live probe offline."""
    now = datetime.now(UTC)
    sessions = [
        _session(1, -10, -8),
        _session(2, -3, -1),
        _session(3, -0.5, 0.5),
        _session(4, 2, 3),
        _session(5, 60, 61),
        _session(6, None, None),
        _session(7, None, -1),
    ]
    monkeypatch.setattr(client, "_CACHE", {now.year: (now, sessions)})
    monkeypatch.setattr(client, "_detect_from_livetiming", lambda: None)


EXPECTED = [(2, "recent"), (3, "active"), (4, "upcoming"), (7, "recent")]


def test_sync_schedule_keeps_and_labels_nearby_sessions():
    """Sessions outside the window or without dates are left out."""
    assert [(s.session_key, s.status) for s in client.get_schedule_sync()] == EXPECTED


def test_async_schedule_matches_the_sync_one():
    """Both lookups apply the same rules."""
    result = asyncio.run(client.get_schedule())
    assert [(s.session_key, s.status) for s in result] == EXPECTED


def test_live_probe_replaces_the_matching_session(monkeypatch):
    """The probe has the right time zone, so its entry wins."""
    live = _session(4, -0.1, 1)
    monkeypatch.setattr(client, "_detect_from_livetiming", lambda: live)
    result = asyncio.run(client.get_schedule())
    assert [s for s in result if s.session_key == 4] == [live]
    assert len(result) == len(EXPECTED)


def test_window_arguments_widen_the_result():
    """A wider window includes the older and later sessions."""
    keys = [s.session_key for s in client.get_schedule_sync(window_back_h=12, window_fwd_h=72)]
    assert keys == [1, 2, 3, 4, 5, 7]
