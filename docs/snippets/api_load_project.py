"""
Load a project from SAC files that carry no event/station headers.

Layout:
  - 3 events
  - 10 broadband stations
  - 20 seismograms: events 1 and 2 recorded at 7 stations each,
    event 3 recorded at 6 stations

The SAC files carry their channel codes in the `kcmpnm` header, and their P
picks, labelled in the `ka` header. Each station has one sensor, with
location code 00, at the station.
"""

import json
from pathlib import Path
from typing import Any

from pandas import Timestamp
from sqlmodel import Session, select

from aimbat import actions
from aimbat.core import create_project
from aimbat.db import engine
from aimbat.io import DataType
from aimbat.models import AimbatEvent, AimbatSensor

# ------------------------------------------------------------------ #
# Metadata                                                            #
# ------------------------------------------------------------------ #

EVENTS: list[dict[str, Any]] = [
    {
        "time": "2024-01-12T08:14:33Z",
        "latitude": 37.52,
        "longitude": 143.04,
        "depth": 35000.0,
    },
    {
        "time": "2024-02-28T21:07:55Z",
        "latitude": -23.11,
        "longitude": -67.89,
        "depth": 120000.0,
    },
    {
        "time": "2024-03-09T03:51:20Z",
        "latitude": 51.72,
        "longitude": 178.35,
        "depth": 55000.0,
    },
]

STATIONS: list[dict[str, Any]] = [
    {
        "network_code": "IU",
        "station_code": "ANMO",
        "latitude": 34.946,
        "longitude": -106.457,
        "elevation": 1820.0,
    },
    {
        "network_code": "IU",
        "station_code": "COLA",
        "latitude": 64.874,
        "longitude": -147.861,
        "elevation": 84.0,
    },
    {
        "network_code": "IU",
        "station_code": "GUMO",
        "latitude": 13.589,
        "longitude": 144.868,
        "elevation": 74.0,
    },
    {
        "network_code": "IU",
        "station_code": "HRV",
        "latitude": 42.506,
        "longitude": -71.558,
        "elevation": 200.0,
    },
    {
        "network_code": "IU",
        "station_code": "MAJO",
        "latitude": 36.536,
        "longitude": 138.204,
        "elevation": 399.0,
    },
    {
        "network_code": "IU",
        "station_code": "MIDW",
        "latitude": 28.216,
        "longitude": -177.370,
        "elevation": 150.0,
    },
    {
        "network_code": "IU",
        "station_code": "POHA",
        "latitude": 19.757,
        "longitude": -155.531,
        "elevation": 1936.0,
    },
    {
        "network_code": "IU",
        "station_code": "SSPA",
        "latitude": 40.636,
        "longitude": -77.888,
        "elevation": 270.0,
    },
    {
        "network_code": "IU",
        "station_code": "TATO",
        "latitude": 24.975,
        "longitude": 121.498,
        "elevation": 75.0,
    },
    {
        "network_code": "IU",
        "station_code": "YSS",
        "latitude": 46.958,
        "longitude": 142.760,
        "elevation": 89.0,
    },
]

# Which stations recorded each event (indices into STATIONS list).
# 7 + 7 + 6 = 20 seismograms total.
EVENT_STATION_MAP = {
    0: [0, 1, 2, 3, 4, 5, 6],  # event 1 — 7 seismograms
    1: [0, 1, 2, 3, 4, 5, 6],  # event 2 — 7 seismograms
    2: [0, 1, 2, 3, 4, 5],  # event 3 — 6 seismograms
}

# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #


def write_json(data: dict, path: Path) -> Path:
    path.write_text(json.dumps(data))
    return path


def sac_path(event_idx: int, station_idx: int) -> Path:
    """Return the path to the SAC file for a given event/station pair."""
    return Path(f"data/ev{event_idx + 1:02d}_st{station_idx + 1:02d}.sac")


# ------------------------------------------------------------------ #
# Main                                                                #
# ------------------------------------------------------------------ #

workdir = Path("json_metadata")
workdir.mkdir(exist_ok=True)

# 1. Initialise project
create_project(engine)

# 2. Register events, and stations with their sensors, from JSON
event_files = [
    write_json(ev, workdir / f"event_{i:02d}.json") for i, ev in enumerate(EVENTS)
]
actions.add_data(event_files, DataType.JSON_EVENT)
station_files = [
    write_json(
        {"location_code": "00", "station": st}, workdir / f"station_{i:02d}.json"
    )
    for i, st in enumerate(STATIONS)
]
actions.add_data(station_files, DataType.JSON_STATION)

# 3. Look up the new records by time and by sensor label
with Session(engine) as session:
    event_by_time = {e.time: e.id for e in session.exec(select(AimbatEvent)).all()}
    sensor_by_label = {
        str(s.identity): s.id for s in session.exec(select(AimbatSensor)).all()
    }

# 4. Add the SAC files, linking each to its event and sensor
for ev_idx, st_indices in EVENT_STATION_MAP.items():
    event_id = event_by_time[Timestamp(EVENTS[ev_idx]["time"])]
    for st_idx in st_indices:
        st_meta = STATIONS[st_idx]
        label = f"{st_meta['network_code']}.{st_meta['station_code']}.00"
        actions.add_data(
            [sac_path(ev_idx, st_idx)],
            DataType.SAC,
            event_id=event_id,
            sensor_id=sensor_by_label[label],
        )

# 5. Add the phase P on Z to each event, which takes its first snapshot
for event_id in event_by_time.values():
    actions.add_phase(event_id, "P", "Z")

print("Project ready.")
print(f"  Events:   {len(event_by_time)}")
print(f"  Sensors:  {len(sensor_by_label)}")
