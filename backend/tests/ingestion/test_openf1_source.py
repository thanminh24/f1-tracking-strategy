"""Offline tests for the OpenF1 fallback with a small made-up race."""

import pandas as pd
import pytest
from fastf1.exceptions import DataNotLoadedError

from f1_strategy.ingestion import openf1_source, pipeline

START = pd.Timestamp("2024-03-02T15:00:00+00:00")
LAP_S = 100.0
KEY = "2024_1_R"


def _at(seconds: float) -> str:
    return (START + pd.Timedelta(seconds=seconds)).isoformat()


def _lap(car: int, lap: int, offset_s: float) -> dict:
    return {
        "driver_number": car,
        "lap_number": lap,
        "date_start": _at((lap - 1) * LAP_S + offset_s),
        "lap_duration": LAP_S,
        "duration_sector_1": 30.0,
        "duration_sector_2": 40.0,
        "duration_sector_3": 30.0,
    }


@pytest.fixture
def raw() -> dict:
    """Two cars and four laps. Car 1 stops after lap 2 and loses the lead."""
    tyres = {"driver_number": 1, "tyre_age_at_start": 3}
    return {
        "laps": [_lap(car, lap, car - 1) for car in (1, 2) for lap in (1, 2, 3, 4)],
        "stints": [
            {**tyres, "stint_number": 1, "lap_start": 1, "lap_end": 2, "compound": "SOFT"},
            {**tyres, "stint_number": 2, "lap_start": 3, "lap_end": 4, "compound": "HARD",
             "tyre_age_at_start": 0},
        ],
        "pit": [{"driver_number": 1, "lap_number": 2, "date": _at(222), "lane_duration": 24.0}],
        "position": [
            {"driver_number": 1, "position": 1, "date": _at(-60)},
            {"driver_number": 2, "position": 2, "date": _at(-60)},
            {"driver_number": 1, "position": 2, "date": _at(250)},
            {"driver_number": 2, "position": 1, "date": _at(250)},
        ],
        "weather": [],
        "race_control": [
            {"date": _at(150), "lap_number": 2, "category": "SafetyCar", "flag": None,
             "scope": None, "message": "SAFETY CAR DEPLOYED"},
            {"date": _at(250), "lap_number": 3, "category": "SafetyCar", "flag": None,
             "scope": None, "message": "SAFETY CAR IN THIS LAP"},
        ],
        "session_result": [
            {"driver_number": 2, "position": 1, "points": 25.0},
            {"driver_number": 1, "position": None, "points": 0.0, "dnf": True},
        ],
        "drivers": [
            {"driver_number": n, "name_acronym": f"D0{n}", "full_name": f"Driver {n}",
             "team_name": f"Team {n}"} for n in (1, 2)
        ],
    }


@pytest.fixture
def car_one(raw) -> pd.DataFrame:
    laps = openf1_source.build_entities(KEY, raw)["laps"]
    return laps[laps["car_id"] == "1"].set_index("lap_number")


def test_pit_entry_is_exit_time_minus_time_in_lane(car_one):
    assert car_one.loc[2, "pit_in_ms"] == 198_000
    assert car_one.loc[3, "pit_out_ms"] == 222_000


def test_tyre_age_counts_from_the_age_at_the_start_of_a_stint(car_one):
    assert car_one["compound"].tolist() == ["SOFT", "SOFT", "HARD", "HARD"]
    assert car_one["tyre_life"].tolist() == [4, 5, 1, 2]


def test_position_is_taken_at_the_end_of_each_lap(car_one):
    assert car_one["position"].tolist() == [1, 1, 2, 2]


def test_safety_car_marks_only_the_laps_it_was_out(car_one):
    assert car_one["track_status"].tolist() == ["1", "14", "41", "1"]


def test_results_keep_grid_and_retirement(raw):
    results = openf1_source.build_entities(KEY, raw)["results"].set_index("car_id")
    assert results.loc["1", "status"] == "Retired"
    assert results.loc["1", "grid_position"] == 1
    assert results.loc["2", "position"] == 1


def test_car_a_lap_down_is_marked_as_lapped():
    rows = [{"number_of_laps": 57}, {"number_of_laps": 56}]
    assert openf1_source._statuses(rows) == ["Finished", "Lapped"]


def test_stops_and_stints_are_derived(raw):
    entities = openf1_source.build_entities(KEY, raw)
    assert len(entities["pit_stops"]) == 1
    assert entities["pit_stops"].iloc[0]["total_pit_ms"] == 24_000


def test_openf1_is_used_when_formula_1_refuses(raw, monkeypatch):
    class RefusedSession:
        date = START.tz_localize(None)

        def load(self, **_options):
            raise DataNotLoadedError("refused")

    monkeypatch.setattr(
        openf1_source, "fetch_entities",
        lambda key, _start: openf1_source.build_entities(key, raw),
    )

    entities = pipeline._load_entities(RefusedSession(), KEY)

    assert len(entities["laps"]) == 8
