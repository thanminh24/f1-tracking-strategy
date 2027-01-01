"""Offline tests for the OpenF1 telemetry fallback."""

import pandas as pd
import pytest
from fastf1.exceptions import DataNotLoadedError

from f1_strategy.archive import openf1_telemetry, telemetry_service
from f1_strategy.config import get_settings

ROWS = [
    {"date": f"2024-03-02T15:00:0{second}+00:00", "speed": 180, "rpm": 11000,
     "n_gear": 7, "throttle": 100, "brake": brake, "drs": 8}
    for second, brake in ((0, 0), (1, 0), (2, 100))
]


@pytest.fixture
def refused(tmp_path, monkeypatch):
    def refuse(*_args):
        raise DataNotLoadedError("refused")

    monkeypatch.setenv("F1_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    monkeypatch.setattr(telemetry_service, "_load_session", refuse)
    yield
    get_settings.cache_clear()


def test_distance_is_speed_over_time():
    trace = openf1_telemetry.build_telemetry(ROWS)
    assert trace["distance_m"].tolist() == [0.0, 50.0, 100.0]
    assert trace["brake"].tolist() == [False, False, True]


def test_lap_telemetry_falls_back_to_openf1(refused, monkeypatch):
    trace = openf1_telemetry.build_telemetry(ROWS)
    monkeypatch.setattr(openf1_telemetry, "fetch_lap_telemetry", lambda *_args: trace)

    found = telemetry_service.get_lap_telemetry("2024_1_R", "1", 5)

    pd.testing.assert_frame_equal(found, trace)


def test_track_outline_falls_back_to_openf1(refused, monkeypatch):
    points = pd.DataFrame({"x": [0.0, 1.0], "y": [0.0, 2.0]})
    monkeypatch.setattr(openf1_telemetry, "fetch_track_outline", lambda _key: points)

    found = telemetry_service.get_track_outline("2024_1_R")

    pd.testing.assert_frame_equal(found, points)
