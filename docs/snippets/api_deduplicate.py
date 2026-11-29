"""
Merge events that were imported from sources reporting slightly different
origin times for the same earthquake.

Events are reused on an exact origin-time match, or when the gap is within
`event_duplicate_tolerance`. A gap in the "ambiguous gap" band is refused, and
only a gap beyond `event_duplicate_raise_tolerance` creates a separate
`AimbatEvent` silently. This script finds such near-duplicate events and keeps
the one with the most seismograms. The seismograms of each other event are
deleted with it, and their data sources added again, linked to the kept event.

A seismogram never changes its event, so the merge deletes and adds. The
phases and snapshots of a deleted event go with it, so the script runs before
any processing. Each merge is one transaction. A data source the kept event
cannot take (such as a second seismogram of one station and component) is
refused, and that merge then changes nothing.
"""

from collections import defaultdict

from pandas import Timedelta
from sqlmodel import Session, select

from aimbat.core import add_data_to_project, delete_event
from aimbat.db import engine
from aimbat.io import DataType
from aimbat.models import AimbatEvent

# Merge events whose origin times differ by less than this value.
TIME_TOLERANCE = Timedelta(seconds=10)


def near_duplicates(
    session: Session, tolerance: Timedelta
) -> list[list[AimbatEvent]]:
    """Clusters of events whose consecutive origin times are within `tolerance`."""
    events = session.exec(select(AimbatEvent).order_by(AimbatEvent.time)).all()
    clusters: list[list[AimbatEvent]] = []
    for event in events:
        if clusters and event.time - clusters[-1][-1].time <= tolerance:
            clusters[-1].append(event)
        else:
            clusters.append([event])
    return [cluster for cluster in clusters if len(cluster) > 1]


def merge(session: Session, cluster: list[AimbatEvent]) -> None:
    """Move the data sources of a cluster onto its event with the most seismograms."""
    kept = max(cluster, key=lambda e: len(e.seismograms))
    sources: dict[DataType, list[str]] = defaultdict(list)
    for event in cluster:
        if event.id == kept.id:
            continue
        for seismogram in event.seismograms:
            source = seismogram.datasource
            sources[source.datatype].append(source.sourcename)
        delete_event(session, event.id)
    for datatype, sourcenames in sources.items():
        add_data_to_project(session, sourcenames, datatype, event_id=kept.id)


with Session(engine) as session:
    clusters = [[e.id for e in c] for c in near_duplicates(session, TIME_TOLERANCE)]

for event_ids in clusters:
    with Session(engine) as session:
        cluster = [session.get_one(AimbatEvent, event_id) for event_id in event_ids]
        time = cluster[0].time
        try:
            merge(session, cluster)
        except ValueError as error:
            print(f"Events at {time} not merged: {error}")
            continue
        session.commit()
    print(f"Merged {len(event_ids)} events at {time}.")
