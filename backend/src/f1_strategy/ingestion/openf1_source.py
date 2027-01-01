"""Build archive tables from the OpenF1 API, which needs no account.

Formula 1 asks for an F1TV login for its own archive since October 2026. OpenF1
keeps the same races open, so it is used when that archive refuses a request.
"""

import logging
import time
from typing import Any

import httpx
import pandas as pd

from f1_strategy.ingestion.extractors.pit_stops import extract_pit_stops
from f1_strategy.ingestion.extractors.stints import extract_stints

log = logging.getLogger(__name__)

BASE_URL = "https://api.openf1.org/v1"
REQUEST_GAP_S = 0.4
RETRY_WAIT_S = 10
MAX_TRIES = 4
TIMEOUT_S = 40.0
SESSION_MATCH_WINDOW = pd.Timedelta(hours=12)
SESSION_NAMES = {
    "FP1": "Practice 1",
    "FP2": "Practice 2",
    "FP3": "Practice 3",
    "Q": "Qualifying",
    "SQ": "Sprint Qualifying",
    "SS": "Sprint Shootout",
    "S": "Sprint",
    "R": "Race",
}
TABLES = (
    "laps",
    "stints",
    "pit",
    "position",
    "weather",
    "race_control",
    "session_result",
    "drivers",
)
GREEN = "1"
STATUS_WORDS = (
    ("RED FLAG", "5"),
    ("VSC DEPLOYED", "6"),
    ("VIRTUAL SAFETY CAR DEPLOYED", "6"),
    ("SAFETY CAR DEPLOYED", "4"),
)
CLEAR_WORDS = ("SAFETY CAR IN THIS LAP", "VSC ENDING", "VIRTUAL SAFETY CAR ENDING")

Rows = list[dict[str, Any]]


class OpenF1Error(RuntimeError):
    """Raised when OpenF1 does not have a session."""


def fetch_entities(
    session_key: str, started_at: pd.Timestamp
) -> dict[str, pd.DataFrame]:
    """Download one session and return it as archive tables.

    Args:
        session_key: Key of the form "{year}_{round}_{code}".
        started_at: Planned start in UTC, used to find the session.

    Returns:
        One frame for each archive table except "sessions".

    Raises:
        OpenF1Error: If the session or its laps are missing.
    """
    year, _, code = session_key.split("_")
    with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S) as client:
        number = find_session(client, int(year), code, started_at)
        raw = {name: get_rows(client, name, session_key=number) for name in TABLES}
    if not raw["laps"]:
        raise OpenF1Error(f"no laps for {session_key}")
    return build_entities(session_key, raw)


def build_entities(session_key: str, raw: dict[str, Rows]) -> dict[str, pd.DataFrame]:
    """Turn raw OpenF1 rows into the archive tables."""
    zero = to_times(pd.DataFrame(raw["laps"])["date_start"]).min()
    laps = _build_laps(session_key, raw, zero)
    return {
        "laps": laps,
        "stints": extract_stints(laps),
        "pit_stops": extract_pit_stops(laps),
        "weather": _build_weather(session_key, raw["weather"], zero),
        "race_control": _build_race_control(session_key, raw["race_control"]),
        "results": _build_results(session_key, raw),
    }


def get_rows(client: httpx.Client, path: str, **params: Any) -> Rows:
    """Read one table and wait when the free request limit is reached."""
    for _ in range(MAX_TRIES):
        time.sleep(REQUEST_GAP_S)
        response = client.get(f"/{path}", params=params)
        if response.status_code == httpx.codes.NOT_FOUND:
            return []
        if response.status_code != httpx.codes.TOO_MANY_REQUESTS:
            response.raise_for_status()
            return response.json()
        time.sleep(int(response.headers.get("Retry-After", RETRY_WAIT_S)))
    raise OpenF1Error(f"request limit reached on {path}")


def find_session(
    client: httpx.Client, year: int, code: str, started_at: pd.Timestamp
) -> int:
    rows = get_rows(client, "sessions", year=year, session_name=SESSION_NAMES[code])
    if not rows:
        raise OpenF1Error(f"no {code} sessions in {year}")
    wanted = pd.Timestamp(started_at)
    wanted = wanted.tz_localize("UTC") if wanted.tzinfo is None else wanted
    gaps = {
        row["session_key"]: abs(pd.Timestamp(row["date_start"]) - wanted)
        for row in rows
    }
    best = min(gaps, key=gaps.get)
    if gaps[best] > SESSION_MATCH_WINDOW:
        raise OpenF1Error(f"no {code} session near {started_at}")
    return best


def to_times(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values, utc=True, format="ISO8601")


def _ms_since(values: pd.Series, zero: pd.Timestamp) -> pd.Series:
    return _ms((values - zero).dt.total_seconds())


def _ms(seconds: pd.Series) -> pd.Series:
    numbers = pd.to_numeric(seconds, errors="coerce").astype("float64")
    return (numbers * 1000).round().astype("Int64")


def _build_laps(
    session_key: str, raw: dict[str, Rows], zero: pd.Timestamp
) -> pd.DataFrame:
    laps = pd.DataFrame(raw["laps"]).dropna(subset=["date_start"])
    laps["start"] = to_times(laps["date_start"])
    laps = laps.sort_values(["driver_number", "lap_number"], ignore_index=True)
    laps = _add_tyres(laps, raw["stints"])
    laps = _add_pits(laps, raw["pit"], zero)
    names = pd.DataFrame(raw["drivers"]).set_index("driver_number")
    number = laps["driver_number"]
    return pd.DataFrame(
        {
            "session_key": session_key,
            "car_id": number.astype(str),
            "driver_code": number.map(names["name_acronym"]).astype(str),
            "team": number.map(names["team_name"]).astype(str),
            "lap_number": laps["lap_number"].astype("Int64"),
            "stint": laps["stint"],
            "position": _positions(laps, raw["position"]),
            "lap_time_ms": _ms(laps["lap_duration"]),
            "sector1_ms": _ms(laps["duration_sector_1"]),
            "sector2_ms": _ms(laps["duration_sector_2"]),
            "sector3_ms": _ms(laps["duration_sector_3"]),
            "compound": laps["compound"],
            "tyre_life": laps["tyre_life"],
            "fresh_tyre": laps["fresh"],
            "lap_start_ms": _ms_since(laps["start"], zero),
            "pit_in_ms": laps["pit_in_ms"],
            "pit_out_ms": laps["pit_out_ms"],
            "track_status": _track_status(laps, raw["race_control"]),
            "deleted": pd.Series(False, index=laps.index, dtype="boolean"),
            "is_accurate": laps["lap_duration"].notna().astype("boolean"),
        }
    )


def _add_tyres(laps: pd.DataFrame, stints: Rows) -> pd.DataFrame:
    """Add stint, compound and tyre age to every lap."""
    laps = laps.assign(stint=1, compound="UNKNOWN", tyre_life=pd.NA, fresh=pd.NA)
    for stint in stints:
        first, last = stint["lap_start"], stint["lap_end"]
        if first is None or last is None:
            continue
        rows = laps["driver_number"].eq(stint["driver_number"])
        rows &= laps["lap_number"].between(first, last)
        age = stint.get("tyre_age_at_start") or 0
        laps.loc[rows, "stint"] = stint["stint_number"]
        laps.loc[rows, "compound"] = str(stint["compound"] or "UNKNOWN").upper()
        laps.loc[rows, "tyre_life"] = laps["lap_number"] - first + age + 1
        laps.loc[rows, "fresh"] = age == 0
    return laps.astype(
        {"stint": "Int64", "tyre_life": "Int64", "fresh": "boolean"}
    )


def _add_pits(laps: pd.DataFrame, pits: Rows, zero: pd.Timestamp) -> pd.DataFrame:
    """Add pit times. OpenF1 gives the exit time and the time in the lane."""
    laps["pit_in_ms"] = pd.Series(pd.NA, index=laps.index, dtype="Int64")
    laps["pit_out_ms"] = laps["pit_in_ms"]
    for pit in pits:
        if pit.get("lane_duration") is None or pit["lap_number"] is None:
            continue
        out = pd.Timestamp(pit["date"])
        entry = out - pd.Timedelta(seconds=pit["lane_duration"])
        car = laps["driver_number"].eq(pit["driver_number"])
        lap = laps["lap_number"]
        in_rows = car & lap.eq(pit["lap_number"])
        out_rows = car & lap.eq(pit["lap_number"] + 1)
        laps.loc[in_rows, "pit_in_ms"] = round((entry - zero).total_seconds() * 1000)
        laps.loc[out_rows, "pit_out_ms"] = round((out - zero).total_seconds() * 1000)
    return laps


def _positions(laps: pd.DataFrame, rows: Rows) -> pd.Series:
    """Return the position of each car when it finished each lap."""
    empty = pd.Series(pd.NA, index=laps.index, dtype="Int64")
    if not rows:
        return empty
    known = pd.DataFrame(rows)[["driver_number", "date", "position"]]
    known["at"] = to_times(known["date"])
    seconds = pd.to_numeric(laps["lap_duration"], errors="coerce").fillna(0)
    ends = pd.DataFrame(
        {
            "driver_number": laps["driver_number"],
            "at": laps["start"] + pd.to_timedelta(seconds, unit="s"),
            "row": laps.index,
        }
    )
    known["at"] = known["at"].astype(ends["at"].dtype)
    joined = pd.merge_asof(
        ends.sort_values("at"),
        known.sort_values("at")[["driver_number", "at", "position"]],
        on="at",
        by="driver_number",
    ).set_index("row")
    return joined["position"].reindex(laps.index).astype("Int64")


def _track_status(laps: pd.DataFrame, messages: Rows) -> pd.Series:
    """Return the FastF1 status digits that were active during each lap."""
    changes = _status_changes(messages)
    ends = laps.groupby("driver_number")["start"].shift(-1)
    seconds = pd.to_numeric(laps["lap_duration"], errors="coerce").fillna(0)
    ends = ends.fillna(laps["start"] + pd.to_timedelta(seconds, unit="s"))
    digits = [
        _digits_between(changes, start, end)
        for start, end in zip(laps["start"], ends, strict=True)
    ]
    return pd.Series(digits, index=laps.index)


def _status_changes(messages: Rows) -> list[tuple[pd.Timestamp, str]]:
    changes = []
    for row in messages:
        text = str(row.get("message") or "").upper()
        digit = next((d for words, d in STATUS_WORDS if words in text), None)
        whole_track = row.get("scope") == "Track"
        if any(words in text for words in CLEAR_WORDS):
            digit = GREEN
        elif digit is None and whole_track and row.get("flag") in ("GREEN", "CLEAR"):
            digit = GREEN
        if digit:
            changes.append((pd.Timestamp(row["date"]), digit))
    return sorted(changes)


def _digits_between(
    changes: list[tuple[pd.Timestamp, str]], start: pd.Timestamp, end: pd.Timestamp
) -> str:
    before = [digit for at, digit in changes if at <= start]
    during = [digit for at, digit in changes if start < at < end]
    return "".join(dict.fromkeys([before[-1] if before else GREEN, *during]))


def _build_weather(session_key: str, rows: Rows, zero: pd.Timestamp) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    data = pd.DataFrame(rows)
    return pd.DataFrame(
        {
            "session_key": session_key,
            "t_ms": _ms_since(to_times(data["date"]), zero),
            "air_temp_c": data["air_temperature"].astype(float),
            "track_temp_c": data["track_temperature"].astype(float),
            "humidity_pct": data["humidity"].astype(float),
            "rainfall": data["rainfall"].astype(bool),
            "wind_speed_ms": data["wind_speed"].astype(float),
            "wind_direction_deg": data["wind_direction"].astype("Int64"),
        }
    )


def _build_race_control(session_key: str, rows: Rows) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    data = pd.DataFrame(rows)
    return pd.DataFrame(
        {
            "session_key": session_key,
            "time_utc": to_times(data["date"]).dt.tz_localize(None),
            "lap": data["lap_number"].astype("Int64"),
            "category": data["category"].astype(str),
            "flag": data["flag"].astype(str),
            "scope": data["scope"].astype(str),
            "message": data["message"].astype(str),
        }
    )


def _build_results(session_key: str, raw: dict[str, Rows]) -> pd.DataFrame:
    if not raw["session_result"]:
        return pd.DataFrame()
    data = pd.DataFrame(raw["session_result"])
    names = pd.DataFrame(raw["drivers"]).set_index("driver_number")
    number = data["driver_number"]
    position = pd.to_numeric(data["position"], errors="coerce").astype("Int64")
    points = data["points"] if "points" in data else pd.Series(0.0, index=data.index)
    return pd.DataFrame(
        {
            "session_key": session_key,
            "car_id": number.astype(str),
            "driver_code": number.map(names["name_acronym"]).astype(str),
            "full_name": number.map(names["full_name"]).astype(str),
            "team": number.map(names["team_name"]).astype(str),
            "grid_position": _grid(number, raw["position"]),
            "position": position,
            "classified_position": position.astype("string").fillna("R").astype(str),
            "status": _statuses(raw["session_result"]),
            "points": pd.to_numeric(points, errors="coerce").fillna(0.0),
        }
    )


def _grid(numbers: pd.Series, rows: Rows) -> pd.Series:
    """Return the first known position of each car."""
    first: dict[int, int] = {}
    for row in sorted(rows, key=lambda item: item["date"]):
        first.setdefault(row["driver_number"], row["position"])
    return numbers.map(first).astype("Int64")


def _statuses(rows: Rows) -> list[str]:
    """Return the finish status of each car, with the words FastF1 uses."""
    most_laps = max(row.get("number_of_laps") or 0 for row in rows)
    return [_status(row, most_laps) for row in rows]


def _status(row: dict[str, Any], most_laps: int) -> str:
    labels = (("dns", "Did not start"), ("dsq", "Disqualified"), ("dnf", "Retired"))
    for key, label in labels:
        if row.get(key):
            return label
    return "Lapped" if (row.get("number_of_laps") or 0) < most_laps else "Finished"
