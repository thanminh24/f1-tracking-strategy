"""Car telemetry and track shape from OpenF1, which needs no account."""

from typing import Any

import fastf1
import httpx
import numpy as np
import pandas as pd

from f1_strategy.ingestion.openf1_source import (
    BASE_URL,
    TIMEOUT_S,
    OpenF1Error,
    Rows,
    find_session,
    get_rows,
    to_times,
)

KMH_TO_MS = 3.6
OUTLINE_POINTS = 800


def fetch_lap_telemetry(session_key: str, car_id: str, lap: int) -> pd.DataFrame:
    """Download the speed, gear and pedal trace of one lap."""
    with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S) as client:
        number = _session_number(client, session_key)
        laps = get_rows(
            client, "laps", session_key=number, driver_number=car_id, lap_number=lap
        )
        rows = _rows_in_lap(client, "car_data", number, _timed(laps, session_key)[0])
    if not rows:
        raise OpenF1Error(f"no telemetry for {session_key} car {car_id} lap {lap}")
    return build_telemetry(rows)


def fetch_track_outline(session_key: str) -> pd.DataFrame:
    """Download the path of the fastest lap as x and y points."""
    with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S) as client:
        number = _session_number(client, session_key)
        laps = _timed(get_rows(client, "laps", session_key=number), session_key)
        fastest = min(laps, key=lambda row: row["lap_duration"])
        rows = _rows_in_lap(client, "location", number, fastest)
    points = pd.DataFrame(rows)
    if points.empty:
        raise OpenF1Error(f"no positions for {session_key}")
    stride = max(1, len(points) // OUTLINE_POINTS)
    return points[["x", "y"]].astype(float).iloc[::stride].reset_index(drop=True)


def build_telemetry(rows: Rows) -> pd.DataFrame:
    """Turn raw car rows into a trace. Distance is the speed summed over time."""
    data = pd.DataFrame(rows).sort_values("date", ignore_index=True)
    times = to_times(data["date"])
    seconds = (times - times.iloc[0]).dt.total_seconds()
    speed = data["speed"].astype(float)
    steps = np.diff(seconds, prepend=0.0)
    return pd.DataFrame(
        {
            "t_ms": (seconds * 1000).round().astype("Int64"),
            "distance_m": (speed / KMH_TO_MS * steps).cumsum(),
            "speed_kmh": speed,
            "rpm": data["rpm"].astype(float),
            "gear": data["n_gear"].astype("Int64"),
            "throttle": data["throttle"].astype(float),
            "brake": data["brake"].astype(float) > 0,
            "drs": data["drs"].astype("Int64"),
        }
    )


def _session_number(client: httpx.Client, session_key: str) -> int:
    year, round_num, code = session_key.split("_")
    started_at = fastf1.get_session(int(year), int(round_num), code).date
    return find_session(client, int(year), code, started_at)


def _timed(laps: Rows, session_key: str) -> Rows:
    timed = [row for row in laps if row["date_start"] and row["lap_duration"]]
    if not timed:
        raise OpenF1Error(f"no timed laps for {session_key}")
    return timed


def _rows_in_lap(
    client: httpx.Client, path: str, number: int, lap: dict[str, Any]
) -> Rows:
    start = pd.Timestamp(lap["date_start"])
    end = start + pd.Timedelta(seconds=lap["lap_duration"])
    window = {"date>": start.isoformat(), "date<": end.isoformat()}
    query = {"session_key": number, "driver_number": lap["driver_number"], **window}
    return get_rows(client, path, **query)
