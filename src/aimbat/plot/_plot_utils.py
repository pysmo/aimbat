"""Prepare seismogram data for plotting."""

import uuid

import pandas as pd

from pysmo import MiniSeismogram
from pysmo.functions import clone_to_mini, detrend, normalize, resample
from pysmo.tools.azdist import distance

from aimbat.logger import logger
from aimbat.models import AimbatEvent, AimbatSeismogram, AimbatStation

__all__ = ["clean_timedelta", "event_seismograms", "station_seismograms"]

_RESAMPLE_DELTA = pd.Timedelta(0.1, unit="s")


def clean_timedelta(x: float, _: int | None) -> str:
    """Format elapsed seconds as `[-]MM:SS` for a matplotlib tick formatter."""
    sign = "-" if x < 0 else ""
    total_seconds = abs(int(x))
    minutes, seconds = divmod(total_seconds, 60)
    return f"{sign}{minutes:02d}:{seconds:02d}"


def _prepare_seismogram_for_plotting(seismogram: AimbatSeismogram) -> MiniSeismogram:
    """Prepare a copy of a seismogram for plotting.

    Removes any linear trend, resamples to a fixed sample interval, and
    normalises the amplitude by its absolute maximum. No filter is applied,
    since filters are parameters of a phase.

    Args:
        seismogram: Seismogram to prepare.

    Returns:
        A new, independent seismogram ready for plotting.
    """
    logger.debug(f"Preparing seismogram {seismogram.id} for plotting.")
    preped_seis = clone_to_mini(MiniSeismogram, seismogram)
    detrend(preped_seis)
    resample(preped_seis, _RESAMPLE_DELTA)
    normalize(preped_seis)
    return preped_seis


def _initial_picks(seismogram: AimbatSeismogram) -> list[pd.Timestamp]:
    return sorted(pick.time for pick in seismogram.picks)


def event_seismograms(
    event: AimbatEvent, component: str | None = None
) -> list[tuple[MiniSeismogram, AimbatStation, float, list[pd.Timestamp], uuid.UUID]]:
    """Get the seismograms of an event ordered by descending great circle distance.

    Note:
        Each seismogram is prepared synchronously in
        `_prepare_seismogram_for_plotting`, with no batching or progress
        feedback. For an event with a large number of seismograms, the plot
        window can take a noticeable moment to appear.

    Args:
        event: AimbatEvent.
        component: Component of the seismograms. All components if `None`.

    Returns:
        List of tuples containing the seismogram, station, distance of the
            sensor from the event, initial picks, and seismogram ID for each
            seismogram.
    """

    data = [
        (
            _prepare_seismogram_for_plotting(s),
            s.station,
            distance(s.sensor, s.event) / 1000,
            _initial_picks(s),
            s.id,
        )
        for s in event.seismograms
        if component is None or s.component == component
    ]
    data.sort(key=lambda x: x[2], reverse=True)
    return data


def station_seismograms(
    station: AimbatStation, component: str | None = None
) -> list[tuple[MiniSeismogram, AimbatEvent, list[pd.Timestamp], uuid.UUID]]:
    """Get the seismograms of a station ordered by event time.

    Note:
        See `event_seismograms`. The same synchronous, unbatched preparation
        cost applies here.

    Args:
        station: AimbatStation.
        component: Component of the seismograms. All components if `None`.

    Returns:
        List of tuples containing the seismogram, event, initial picks, and
            seismogram ID for each seismogram.
    """
    data = [
        (_prepare_seismogram_for_plotting(s), s.event, _initial_picks(s), s.id)
        for s in station.seismograms
        if component is None or s.component == component
    ]
    data.sort(key=lambda x: x[1].time)
    return data
