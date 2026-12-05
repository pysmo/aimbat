"""Unit tests for aimbat._cli.data."""

import uuid

import pytest

from aimbat._cli.data import _print_dry_run_sources
from aimbat.actions import AddDataResult, AddedDataSource


def test_dry_run_summary_counts_distinct_records(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two data sources of one new event count as one event added."""
    event, new_station, old_station = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    new_sensor, other_sensor = uuid.uuid4(), uuid.uuid4()
    sources = [
        AddedDataSource(
            sourcename=f"source{i}",
            station_id=station,
            sensor_id=sensor,
            event_id=event,
            seismogram_id=uuid.uuid4(),
            new_station=station == new_station,
            new_sensor=sensor == new_sensor,
            new_event=True,
            new_seismogram=True,
        )
        for i, (station, sensor) in enumerate(
            (
                (new_station, new_sensor),
                (new_station, new_sensor),
                (old_station, other_sensor),
            )
        )
    ]
    result = AddDataResult(sources=sources, pick_changes=[], dry_run=True, warnings=[])

    _print_dry_run_sources(result)

    output = " ".join(capsys.readouterr().out.split())
    assert (
        "1 station(s) added, 1 skipped. 1 sensor(s) added, 1 skipped. "
        "1 event(s) added, 0 skipped. 3 seismogram(s) added, 0 skipped." in output
    )
