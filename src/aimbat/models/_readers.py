"""Read models derived from the ORM layer, for display and export.

These models flatten and enrich ORM instances (adding shortened IDs and
aggregated quality statistics) for consumption by the CLI, TUI, and export
commands. They are built via `from_*` classmethods rather than validated
directly from user input.
"""

from typing import TYPE_CHECKING, Self
from uuid import UUID

from pandas import Timestamp
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from aimbat.logger import logger
from aimbat.types import PydanticTimedelta, PydanticTimestamp
from aimbat.utils import mean_and_sem, mean_and_sem_timedelta
from aimbat.utils.formatters import (
    fmt_depth_km,
    fmt_flip,
    fmt_float_sem,
    fmt_timedelta,
    fmt_timedelta_sem,
    fmt_timestamp,
)

from ._format import RichColSpec, TuiColSpec

if TYPE_CHECKING:
    from sqlmodel import Session

    from aimbat.core._validity import Validity

    from ._models import (
        AimbatEvent,
        AimbatPhase,
        AimbatPick,
        AimbatSeismogram,
        AimbatSeismogramParameters,
        AimbatSeismogramParametersSnapshot,
        AimbatSeismogramQualitySnapshot,
        AimbatSensor,
        AimbatSnapshot,
        AimbatStation,
    )

__all__ = [
    "AimbatEventRead",
    "AimbatPhaseRead",
    "AimbatPickRead",
    "AimbatPickSummary",
    "AimbatSeismogramParametersRead",
    "AimbatSeismogramRead",
    "AimbatSensorRead",
    "AimbatSnapshotRead",
    "AimbatStationRead",
    "SeismogramQualityStats",
    "SnapshotResults",
    "SnapshotSeismogramResult",
]

_ID_COLUMN = RichColSpec(style="yellow", no_wrap=True, highlight=False)
_FK_COLUMN = RichColSpec(style="magenta", no_wrap=True, highlight=False)


class SeismogramQualityStats(BaseModel):
    """Aggregated quality statistics of the members of a phase.

    Built from live quality (`from_phase`) or from the frozen quality of a
    snapshot (`from_snapshot`). All mean fields are `None` when no member has
    a value. SEM fields are `None` when fewer than two values are available.

    For the live, DB-independent CC-only equivalent (computed straight from
    an `ICCS` instance), see `aimbat.core.CcStats`.
    """

    model_config = ConfigDict(frozen=True)

    phase_id: UUID = Field(
        title="Phase ID",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    snapshot_id: UUID | None = Field(
        default=None,
        title="Snapshot ID",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    count: int = Field(
        title="Count",
        description=(
            "Number of members, whether or not they have quality values. The "
            + "mean and SEM fields aggregate only the members that have them."
        ),
    )
    cc_mean: float | None = Field(default=None, title="ICCS CC mean")
    cc_mean_sem: float | None = Field(default=None, title="ICCS CC mean SEM")
    mccc_cc_mean: float | None = Field(default=None, title="MCCC CC mean")
    mccc_cc_mean_sem: float | None = Field(default=None, title="MCCC CC mean SEM")
    mccc_cc_std: float | None = Field(default=None, title="MCCC CC std")
    mccc_cc_std_sem: float | None = Field(default=None, title="MCCC CC std SEM")
    mccc_error: PydanticTimedelta | None = Field(default=None, title="MCCC err Δt (s)")
    mccc_error_sem: PydanticTimedelta | None = Field(
        default=None, title="MCCC err Δt SEM (s)"
    )
    mccc_rmse: PydanticTimedelta | None = Field(default=None, title="MCCC RMSE (s)")

    @property
    def cc_display(self) -> str:
        """ICCS CC mean ± SEM, formatted for display."""
        return fmt_float_sem(self.cc_mean, self.cc_mean_sem)

    @property
    def mccc_cc_mean_display(self) -> str:
        """MCCC CC mean ± SEM, formatted for display."""
        return fmt_float_sem(self.mccc_cc_mean, self.mccc_cc_mean_sem)

    @property
    def mccc_cc_std_display(self) -> str:
        """MCCC CC std ± SEM, formatted for display."""
        return fmt_float_sem(self.mccc_cc_std, self.mccc_cc_std_sem)

    @property
    def mccc_error_display(self) -> str:
        """MCCC arrival-time error mean ± SEM in seconds, formatted for display."""
        return fmt_timedelta_sem(self.mccc_error, self.mccc_error_sem)

    @property
    def mccc_rmse_display(self) -> str:
        """MCCC RMSE in seconds, formatted for display."""
        return fmt_timedelta(self.mccc_rmse)

    @classmethod
    def from_phase(cls, phase: "AimbatPhase", validity: "Validity") -> Self:
        """Build quality stats from the valid live quality of a phase's members.

        Warning:
            This method may trigger lazy-loading of `phase.seismogram_parameters`,
            their `quality` and `phase.quality`. For performance, load them with
            `selectinload` before calling.

        Args:
            phase: The phase.
            validity: Validity covering the phase.

        Returns:
            Aggregated quality statistics.
        """
        logger.debug(f"Building quality stats for phase {phase.id}.")
        members = phase.seismogram_parameters
        mccc_qualities = [
            m.quality
            for m in members
            if m.quality is not None and validity.mccc_member(phase.id, m.seismogram_id)
        ]

        cc_mean, cc_mean_sem = mean_and_sem(
            [
                m.quality.iccs_cc
                for m in members
                if m.quality is not None
                and m.quality.iccs_cc is not None
                and validity.iccs_cc(phase.id, m.seismogram_id)
            ]
        )
        mccc_cc_mean, mccc_cc_mean_sem = mean_and_sem(
            [q.mccc_cc_mean for q in mccc_qualities if q.mccc_cc_mean is not None]
        )
        mccc_cc_std, mccc_cc_std_sem = mean_and_sem(
            [q.mccc_cc_std for q in mccc_qualities if q.mccc_cc_std is not None]
        )
        mccc_error, mccc_error_sem = mean_and_sem_timedelta(
            [q.mccc_error for q in mccc_qualities if q.mccc_error is not None]
        )
        mccc_rmse = (
            phase.quality.mccc_rmse
            if validity.mccc(phase.id) and phase.quality is not None
            else None
        )

        return cls(
            phase_id=phase.id,
            count=len(members),
            cc_mean=cc_mean,
            cc_mean_sem=cc_mean_sem,
            mccc_cc_mean=mccc_cc_mean,
            mccc_cc_mean_sem=mccc_cc_mean_sem,
            mccc_cc_std=mccc_cc_std,
            mccc_cc_std_sem=mccc_cc_std_sem,
            mccc_error=mccc_error,
            mccc_error_sem=mccc_error_sem,
            mccc_rmse=mccc_rmse,
        )

    @classmethod
    def from_snapshot(cls, snapshot: "AimbatSnapshot") -> Self:
        """Build quality stats from the frozen quality of a snapshot.

        The values are aggregated as frozen: a snapshot holds only values that
        were valid when it was taken.

        Args:
            snapshot: The snapshot.

        Returns:
            Aggregated quality statistics.
        """
        logger.debug(f"Building quality stats for snapshot {snapshot.id}.")
        records = snapshot.seismogram_quality_snapshots

        cc_mean, cc_mean_sem = mean_and_sem(
            [r.iccs_cc for r in records if r.iccs_cc is not None]
        )
        mccc_cc_mean, mccc_cc_mean_sem = mean_and_sem(
            [r.mccc_cc_mean for r in records if r.mccc_cc_mean is not None]
        )
        mccc_cc_std, mccc_cc_std_sem = mean_and_sem(
            [r.mccc_cc_std for r in records if r.mccc_cc_std is not None]
        )
        mccc_error, mccc_error_sem = mean_and_sem_timedelta(
            [r.mccc_error for r in records if r.mccc_error is not None]
        )
        pq = snapshot.phase_quality_snapshot
        mccc_rmse = pq.mccc_rmse if pq is not None else None

        return cls(
            phase_id=snapshot.phase_id,
            snapshot_id=snapshot.id,
            count=snapshot.seismogram_count,
            cc_mean=cc_mean,
            cc_mean_sem=cc_mean_sem,
            mccc_cc_mean=mccc_cc_mean,
            mccc_cc_mean_sem=mccc_cc_mean_sem,
            mccc_cc_std=mccc_cc_std,
            mccc_cc_std_sem=mccc_cc_std_sem,
            mccc_error=mccc_error,
            mccc_error_sem=mccc_error_sem,
            mccc_rmse=mccc_rmse,
        )


class AimbatEventRead(BaseModel):
    """Read model for AimbatEvent including computed counts."""

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the event",
        json_schema_extra={
            "rich": RichColSpec(style="yellow"),  # type: ignore[dict-item]
        },
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "tui": TuiColSpec(display_title="ID"),  # type: ignore[dict-item]
            "rich": RichColSpec(display_title="ID", style="yellow", highlight=False),  # type: ignore[dict-item]
        },
    )
    time: PydanticTimestamp = Field(
        title="Event time",
        description="Origin time of the event",
        json_schema_extra={
            "tui": TuiColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
        },
    )
    latitude: float = Field(
        title="Latitude",
        description="Latitude of the event",
    )
    longitude: float = Field(
        title="Longitude",
        description="Longitude of the event",
    )
    depth: float | None = Field(
        title="Depth",
        description="Depth of the event",
        json_schema_extra={
            "tui": TuiColSpec(display_title="Depth km", formatter=fmt_depth_km),  # type: ignore[dict-item]
            "rich": RichColSpec(
                display_title=r"Depth \[km]", justify="right", formatter=fmt_depth_km
            ),  # type: ignore[dict-item]
        },
    )
    seismogram_count: int = Field(
        title="Seismograms",
        description="Number of seismograms of this event",
    )
    station_count: int = Field(
        title="Stations",
        description="Number of stations with a seismogram of this event",
    )
    phase_count: int = Field(
        title="Phases",
        description="Number of phases of this event",
    )
    snapshot_count: int = Field(
        title="Snapshots",
        description="Number of snapshots of all phases of this event",
    )

    @classmethod
    def from_event(cls, event: "AimbatEvent", session: "Session | None" = None) -> Self:
        """Create an AimbatEventRead from an AimbatEvent ORM instance."""
        data = event.model_dump()

        if session is not None:
            from aimbat.utils import uuid_shortener

            data["short_id"] = uuid_shortener(session, event)

        data.update(
            {
                "seismogram_count": event.seismogram_count or 0,
                "station_count": event.station_count or 0,
                "phase_count": event.phase_count or 0,
                "snapshot_count": event.snapshot_count or 0,
            }
        )
        return cls(**data)


class AimbatPhaseRead(BaseModel):
    """Read model for AimbatPhase including its members and completed state."""

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the phase",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "tui": TuiColSpec(display_title="ID"),  # type: ignore[dict-item]
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    name: str = Field(title="Phase", description="Phase name")
    component: str = Field(
        title="Component",
        description="Component of the channels of the phase's members",
    )
    completed: bool = Field(
        title="Completed",
        description="Whether the phase is marked as completed",
        json_schema_extra={"tui": TuiColSpec(text_align="center")},  # type: ignore[dict-item]
    )
    member_count: int = Field(title="Members", description="Number of members")
    picked_member_count: int = Field(
        title="With pick",
        description="Number of members with an initial pick",
    )
    snapshot_count: int = Field(title="Snapshots", description="Number of snapshots")
    event_id: UUID = Field(
        title="Event ID",
        description="ID of the phase's event",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    short_event_id: str | None = Field(
        default=None,
        title="Short Event ID",
        description="Shortened unique identifier of the phase's event",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="Event ID", style="magenta", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )

    @classmethod
    def from_phase(cls, phase: "AimbatPhase", session: "Session | None" = None) -> Self:
        """Create an AimbatPhaseRead from an AimbatPhase ORM instance.

        Warning:
            `phase.parameters` and the deferred counts should be loaded before
            calling (see `undefer_counts`).
        """
        short_id = None
        short_event_id = None
        if session is not None:
            from aimbat.utils import uuid_shortener

            short_id = uuid_shortener(session, phase)
            short_event_id = uuid_shortener(session, phase.event)

        return cls(
            id=phase.id,
            short_id=short_id,
            name=phase.name,
            component=phase.component,
            completed=phase.parameters.completed,
            member_count=phase.member_count or 0,
            picked_member_count=phase.picked_member_count or 0,
            snapshot_count=phase.snapshot_count or 0,
            event_id=phase.event_id,
            short_event_id=short_event_id,
        )


class AimbatStationRead(BaseModel):
    """Read model for AimbatStation including computed counts."""

    model_config = ConfigDict(
        frozen=True, alias_generator=to_camel, populate_by_name=True
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the station",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "tui": TuiColSpec(display_title="ID"),  # type: ignore[dict-item]
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    network_code: str = Field(title="Network", description="SEED network code")
    station_code: str = Field(title="Station", description="SEED station code")
    latitude: float = Field(title="Latitude", description="Station latitude")
    longitude: float = Field(title="Longitude", description="Station longitude")
    elevation: float | None = Field(
        default=None,
        title="Elevation",
        description="Elevation of the local ground surface at the station",
        json_schema_extra={
            "tui": TuiColSpec(formatter=lambda x: str(int(x))),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=lambda x: str(int(x))),  # type: ignore[dict-item]
        },
    )
    sensor_count: int = Field(
        title="Sensor count",
        description="Number of sensors of this station",
    )
    seismogram_count: int = Field(
        title="Seismogram count",
        description="Number of seismograms recorded at this station",
    )
    event_count: int = Field(
        title="Event count",
        description="Number of events recorded at this station",
    )

    @classmethod
    def from_station(
        cls, station: "AimbatStation", session: "Session | None" = None
    ) -> Self:
        """Create an AimbatStationRead from an AimbatStation ORM instance.

        Args:
            station: The station.
            session: Session for the short ID.
        """
        data = station.model_dump()

        if session is not None:
            from aimbat.utils import uuid_shortener

            data["short_id"] = uuid_shortener(session, station)

        data.update(
            {
                "sensor_count": station.sensor_count or 0,
                "seismogram_count": station.seismogram_count or 0,
                "event_count": station.event_count or 0,
            }
        )
        return cls(**data)


class AimbatSensorRead(BaseModel):
    """Read model for AimbatSensor including computed counts."""

    model_config = ConfigDict(
        frozen=True, alias_generator=to_camel, populate_by_name=True
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the sensor",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    sensor: str = Field(
        title="Sensor", description="Label of the sensor, such as IU.ANMO.00"
    )
    latitude: float = Field(title="Latitude", description="Sensor latitude")
    longitude: float = Field(title="Longitude", description="Sensor longitude")
    elevation: float | None = Field(
        default=None,
        title="Elevation",
        description="Elevation of the sensor itself",
        json_schema_extra={
            "rich": RichColSpec(formatter=lambda x: str(int(x))),  # type: ignore[dict-item]
        },
    )
    depth: float | None = Field(
        default=None,
        title="Depth",
        description="Depth of the sensor below the local ground surface",
    )
    seismogram_count: int = Field(
        title="Seismogram count",
        description="Number of seismograms recorded by this sensor",
    )
    event_count: int = Field(
        title="Event count",
        description="Number of events recorded by this sensor",
    )
    station_id: UUID = Field(
        title="Station ID",
        description="ID of the sensor's station.",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    short_station_id: str | None = Field(
        default=None,
        title="Short Station ID",
        description="Shortened unique identifier of the sensor's station.",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="Station ID",
                style="magenta",
                no_wrap=True,
                highlight=False,
            ),  # type: ignore[dict-item]
        },
    )

    @classmethod
    def from_sensor(
        cls, sensor: "AimbatSensor", session: "Session | None" = None
    ) -> Self:
        """Create an AimbatSensorRead from an AimbatSensor ORM instance.

        Args:
            sensor: The sensor.
            session: Session for the short IDs.
        """
        short_id = None
        short_station_id = None
        if session is not None:
            from aimbat.utils import uuid_shortener

            short_id = uuid_shortener(session, sensor)
            short_station_id = uuid_shortener(session, sensor.station)

        return cls(
            id=sensor.id,
            short_id=short_id,
            sensor=str(sensor.identity),
            latitude=sensor.latitude,
            longitude=sensor.longitude,
            elevation=sensor.elevation,
            depth=sensor.depth,
            seismogram_count=sensor.seismogram_count or 0,
            event_count=sensor.event_count or 0,
            station_id=sensor.station_id,
            short_station_id=short_station_id,
        )


class AimbatSeismogramRead(BaseModel):
    """Read model for AimbatSeismogram: the observation, without processing state."""

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the seismogram",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "tui": TuiColSpec(display_title="ID"),  # type: ignore[dict-item]
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    channel: str = Field(
        title="Channel", description="Label of the channel, such as IU.ANMO.00.BHZ."
    )
    begin_time: PydanticTimestamp = Field(
        title="Begin time",
        description="Start time of the seismogram.",
        json_schema_extra={
            "tui": TuiColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
        },
    )
    picks: str = Field(
        title="Picks",
        description="Phase names of the seismogram's initial picks, sorted.",
    )
    event_id: UUID = Field(
        title="Event ID",
        description="ID of the seismogram's event.",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    short_event_id: str | None = Field(
        default=None,
        title="Short Event ID",
        description="Shortened unique identifier of the seismogram's event.",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="Event ID", style="magenta", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )

    @classmethod
    def from_seismogram(
        cls, seismogram: "AimbatSeismogram", session: "Session | None" = None
    ) -> Self:
        """Create an AimbatSeismogramRead from an AimbatSeismogram ORM instance.

        Warning:
            `seismogram.picks` should be loaded before calling.

        Args:
            seismogram: The seismogram.
            session: Session for the short IDs.
        """
        short_id = None
        short_event_id = None
        if session is not None:
            from aimbat.utils import uuid_shortener

            short_id = uuid_shortener(session, seismogram)
            short_event_id = uuid_shortener(session, seismogram.event)

        return cls(
            id=seismogram.id,
            short_id=short_id,
            channel=str(seismogram.channel),
            begin_time=seismogram.begin_time,
            picks=", ".join(sorted(p.phase_name for p in seismogram.picks)),
            event_id=seismogram.event_id,
            short_event_id=short_event_id,
        )


class AimbatPickRead(BaseModel):
    """Read model for AimbatPick, with the channel of its seismogram."""

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the pick",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    phase_name: str = Field(title="Phase", description="Name of the phase picked.")
    time: PydanticTimestamp = Field(
        title="Time",
        description="Observed arrival time of the phase (UTC).",
        json_schema_extra={
            "rich": RichColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
        },
    )
    channel: str = Field(
        title="Channel", description="Label of the channel, such as IU.ANMO.00.BHZ."
    )
    seismogram_id: UUID = Field(
        title="Seismogram ID",
        description="ID of the seismogram picked.",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    short_seismogram_id: str | None = Field(
        default=None,
        title="Short Seismogram ID",
        description="Shortened unique identifier of the seismogram picked.",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="Seismogram ID",
                style="magenta",
                no_wrap=True,
                highlight=False,
            ),  # type: ignore[dict-item]
        },
    )

    @classmethod
    def from_pick(cls, pick: "AimbatPick", session: "Session | None" = None) -> Self:
        """Create an AimbatPickRead from an AimbatPick ORM instance.

        Args:
            pick: The pick.
            session: Session for the short IDs.
        """
        short_id = None
        short_seismogram_id = None
        if session is not None:
            from aimbat.utils import uuid_shortener

            short_id = uuid_shortener(session, pick)
            short_seismogram_id = uuid_shortener(session, pick.seismogram)

        return cls(
            id=pick.id,
            short_id=short_id,
            phase_name=pick.phase_name,
            time=pick.time,
            channel=str(pick.seismogram.channel),
            seismogram_id=pick.seismogram_id,
            short_seismogram_id=short_seismogram_id,
        )


class AimbatPickSummary(BaseModel):
    """Number of seismograms of an event with an initial pick of a phase name.

    One row per phase name and component found among the initial picks of an
    event. Components without a pick of that name have no row.
    """

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    event_id: UUID = Field(
        title="Event ID",
        description="ID of the event.",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    short_event_id: str | None = Field(
        default=None,
        title="Short Event ID",
        description="Shortened unique identifier of the event.",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="Event ID", style="magenta", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    phase_name: str = Field(title="Phase", description="Name of the phase picked.")
    component: str = Field(
        title="Component", description="Component of the seismograms picked."
    )
    picked: int = Field(
        title="Picked",
        description="Number of the event's seismograms on the component with a pick"
        + " of the phase name.",
    )
    seismograms: int = Field(
        title="Seismograms",
        description="Number of the event's seismograms on the component.",
    )


class AimbatSeismogramParametersRead(BaseModel):
    """Read model for one member of a phase: its processing state and quality."""

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    seismogram_id: UUID = Field(
        title="ID",
        description="ID of the member seismogram.",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_seismogram_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier of the member seismogram.",
        json_schema_extra={
            "tui": TuiColSpec(display_title="ID"),  # type: ignore[dict-item]
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    channel: str = Field(
        title="Channel", description="Label of the channel, such as IU.ANMO.00.BHZ."
    )
    initial_pick: PydanticTimestamp | None = Field(
        title="Initial pick",
        description="Initial pick of the phase, or `None` if the member has none.",
        json_schema_extra={
            "tui": TuiColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
        },
    )
    select: bool | None = Field(
        title="Select",
        description="Whether the member is selected for processing, or `None` if "
        + "the member has no initial pick.",
        json_schema_extra={"tui": TuiColSpec(text_align="center")},  # type: ignore[dict-item]
    )
    flip: bool | None = Field(
        title="Flip",
        description="Whether the member is flipped for processing, or `None` if "
        + "the member has no initial pick.",
        json_schema_extra={
            "tui": TuiColSpec(text_align="center", formatter=fmt_flip),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=fmt_flip),  # type: ignore[dict-item]
        },
    )
    delta_t: PydanticTimedelta | None = Field(
        title="Δt (s)",
        description="Refined pick minus initial pick in seconds.",
    )
    mccc_error: PydanticTimedelta | None = Field(
        title="MCCC err Δt (s)",
        description="Uncertainty of the MCCC pick in seconds.",
    )
    mccc_refused: bool | None = Field(
        title="MCCC refused",
        description="Whether MCCC left the pick unrefined.",
    )
    iccs_cc: float | None = Field(
        title="Stack CC",
        description="Cross-correlation coefficient with ICCS stack.",
    )
    mccc_cc_mean: float | None = Field(
        title="MCCC CC",
        description="Mean cross-correlation coefficient of MCCC cluster.",
    )
    mccc_cc_std: float | None = Field(
        title="MCCC CC std",
        description="Standard deviation of cross-correlation coefficients in MCCC cluster.",
    )
    phase_id: UUID = Field(
        title="Phase ID",
        description="ID of the phase.",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    event_time: PydanticTimestamp = Field(
        title="Event time",
        description="Origin time of the event of the phase (UTC).",
        json_schema_extra={
            "tui": TuiColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
        },
    )
    phase_name: str = Field(title="Phase", description="Name of the phase.")
    component: str = Field(title="Component", description="Component of the phase.")

    @classmethod
    def from_parameters(
        cls,
        parameters: "AimbatSeismogramParameters",
        initial_pick: Timestamp | None,
        validity: "Validity",
        session: "Session | None" = None,
    ) -> Self:
        """Create a read model from one member's seismogram parameters.

        Warning:
            `parameters.seismogram`, `parameters.phase.event` and
            `parameters.quality` should be loaded before calling.

        Args:
            parameters: The member's seismogram parameters.
            initial_pick: The member's initial pick of the phase, if any.
            validity: Validity covering the phase.
            session: Session for the short ID.
        """
        seismogram = parameters.seismogram
        short_seismogram_id = None
        if session is not None:
            from aimbat.utils import uuid_shortener

            short_seismogram_id = uuid_shortener(session, seismogram)

        delta_t = (
            parameters.refined_pick - initial_pick
            if parameters.refined_pick is not None and initial_pick is not None
            else None
        )
        quality = parameters.quality
        iccs_valid = validity.iccs_cc(parameters.phase_id, parameters.seismogram_id)
        iccs_quality = quality if iccs_valid else None
        mccc_valid = validity.mccc_member(parameters.phase_id, parameters.seismogram_id)
        mccc_quality = quality if mccc_valid else None
        return cls(
            seismogram_id=seismogram.id,
            short_seismogram_id=short_seismogram_id,
            channel=str(seismogram.channel),
            initial_pick=initial_pick,
            select=parameters.select if initial_pick is not None else None,
            flip=parameters.flip if initial_pick is not None else None,
            delta_t=delta_t,
            mccc_error=mccc_quality.mccc_error if mccc_quality else None,
            mccc_refused=mccc_quality.mccc_refused if mccc_quality else None,
            iccs_cc=iccs_quality.iccs_cc if iccs_quality else None,
            mccc_cc_mean=mccc_quality.mccc_cc_mean if mccc_quality else None,
            mccc_cc_std=mccc_quality.mccc_cc_std if mccc_quality else None,
            phase_id=parameters.phase_id,
            event_time=parameters.phase.event.time,
            phase_name=parameters.phase.name,
            component=parameters.phase.component,
        )


class AimbatSnapshotRead(BaseModel):
    """Read model for AimbatSnapshot with member counts."""

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: UUID = Field(
        title="ID",
        description="Unique identifier for the snapshot",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    short_id: str | None = Field(
        default=None,
        title="Short ID",
        description="Shortened unique identifier",
        json_schema_extra={
            "tui": TuiColSpec(display_title="ID"),  # type: ignore[dict-item]
            "rich": RichColSpec(
                display_title="ID", style="yellow", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )
    sequence: int = Field(
        title="Seq",
        description="Monotonic per-phase snapshot counter",
    )
    automatic: bool = Field(
        title="Auto", description="Whether this snapshot was created automatically"
    )
    time: PydanticTimestamp = Field(
        title="Time",
        description="Timestamp of the snapshot",
        json_schema_extra={
            "tui": TuiColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
            "rich": RichColSpec(formatter=fmt_timestamp),  # type: ignore[dict-item]
        },
    )
    comment: str | None = Field(
        title="Comment", description="Optional comment for the snapshot"
    )
    seismogram_count: int = Field(
        title="Members",
        description="Number of members frozen in the snapshot",
    )
    selected_seismogram_count: int = Field(
        title="Selected",
        description="Number of selected members in the snapshot",
    )
    flipped_seismogram_count: int = Field(
        title="Flipped",
        description="Number of flipped members in the snapshot",
    )
    cc_mean: float | None = Field(
        default=None,
        title="Stack CC (mean)",
        description="Mean cross-correlation coefficient for this snapshot",
    )
    cc_sem: float | None = Field(
        default=None,
        title="Stack CC (SEM)",
        description="Standard error of the mean of cross-correlation coefficients for this snapshot",
    )
    mccc: bool = Field(
        title="MCCC",
        description="Whether the snapshot holds MCCC results",
    )
    phase_id: UUID = Field(
        title="Phase ID",
        description="ID of the snapshot's phase",
        json_schema_extra={"rich": _FK_COLUMN},  # type: ignore[dict-item]
    )
    short_phase_id: str | None = Field(
        default=None,
        title="Short Phase ID",
        description="Shortened unique identifier of the snapshot's phase",
        json_schema_extra={
            "rich": RichColSpec(
                display_title="Phase ID", style="magenta", no_wrap=True, highlight=False
            ),  # type: ignore[dict-item]
        },
    )

    @classmethod
    def from_snapshot(
        cls, snapshot: "AimbatSnapshot", session: "Session | None" = None
    ) -> Self:
        """Create an AimbatSnapshotRead from an AimbatSnapshot ORM instance."""
        short_id = None
        short_phase_id = None
        if session is not None:
            from aimbat.utils import uuid_shortener

            short_id = uuid_shortener(session, snapshot)
            short_phase_id = uuid_shortener(session, snapshot.phase)

        cc_mean, cc_sem = mean_and_sem(
            [
                q.iccs_cc
                for q in snapshot.seismogram_quality_snapshots
                if q.iccs_cc is not None
            ]
        )
        pq = snapshot.phase_quality_snapshot

        return cls(
            id=snapshot.id,
            short_id=short_id,
            sequence=snapshot.sequence,
            time=snapshot.time,
            comment=snapshot.comment,
            automatic=snapshot.automatic,
            seismogram_count=snapshot.seismogram_count,
            selected_seismogram_count=snapshot.selected_seismogram_count,
            flipped_seismogram_count=snapshot.flipped_seismogram_count,
            cc_mean=cc_mean,
            cc_sem=cc_sem,
            mccc=pq is not None and pq.mccc_rmse is not None,
            phase_id=snapshot.phase_id,
            short_phase_id=short_phase_id,
        )


class SnapshotSeismogramResult(BaseModel):
    """Per-member result record from a snapshot.

    Joins the frozen parameters and quality of one member. Only snapshots with
    MCCC results have meaningful MCCC columns. `iccs_cc` is populated whenever
    ICCS was run before the snapshot was taken.

    Scalars that hold for the whole snapshot (`snapshot_id`, `event_id`,
    `mccc_rmse`) are not repeated here. They live in the enclosing
    `SnapshotResults` envelope.
    """

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    seismogram_id: UUID = Field(
        title="Seismogram ID",
        json_schema_extra={"rich": _ID_COLUMN},  # type: ignore[dict-item]
    )
    network_code: str | None = Field(
        default=None,
        title="Network",
        description="SEED network code, or `None` if the seismogram was deleted.",
    )
    station_code: str | None = Field(
        default=None,
        title="Station",
        description="SEED station code, or `None` if the seismogram was deleted.",
    )
    location_code: str | None = Field(
        default=None,
        title="Location",
        description="SEED location code, or `None` if the seismogram was deleted.",
    )
    channel_code: str | None = Field(
        default=None,
        title="Channel",
        description="SEED channel code, or `None` if the seismogram was deleted.",
    )
    select: bool = Field(
        title="Select",
        description="Whether this member was selected at snapshot time.",
    )
    flip: bool = Field(
        title="Flip",
        description="Whether this member was flipped at snapshot time.",
    )
    refined_pick: PydanticTimestamp | None = Field(
        default=None,
        title="Refined pick",
        description="Frozen refined pick (absolute timestamp) at snapshot time.",
    )
    iccs_cc: float | None = Field(
        default=None,
        title="Stack CC",
        description="Cross-correlation coefficient with ICCS stack at snapshot time.",
    )
    mccc_cc_mean: float | None = Field(
        default=None,
        title="MCCC CC",
        description="Mean cross-correlation coefficient of MCCC cluster.",
    )
    mccc_cc_std: float | None = Field(
        default=None,
        title="MCCC CC std",
        description="Standard deviation of cross-correlation coefficients in MCCC cluster.",
    )
    mccc_error: PydanticTimedelta | None = Field(
        default=None,
        title="MCCC err Δt (s)",
        description="Uncertainty of the MCCC pick in seconds.",
    )
    mccc_refused: bool | None = Field(
        default=None,
        title="MCCC refused",
        description="Whether MCCC left the pick unrefined.",
    )

    @classmethod
    def from_snapshot_records(
        cls,
        param_snap: "AimbatSeismogramParametersSnapshot",
        quality_snap: "AimbatSeismogramQualitySnapshot | None",
        live_seismogram: "AimbatSeismogram | None",
    ) -> "SnapshotSeismogramResult":
        """Build a result record from pre-loaded snapshot records.

        Args:
            param_snap: Frozen parameters of the member.
            quality_snap: Frozen quality of the member, if any.
            live_seismogram: The live seismogram the snapshot was taken from,
                or `None` if it has since been deleted.

        Returns:
            Assembled result record.
        """
        codes: dict[str, str] = {}
        if live_seismogram is not None:
            channel = live_seismogram.channel
            codes = {
                "network_code": channel.sensor.station.network_code,
                "station_code": channel.sensor.station.station_code,
                "location_code": channel.sensor.location_code,
                "channel_code": channel.channel_code,
            }
        return cls(
            seismogram_id=param_snap.seismogram_id,
            **codes,
            select=param_snap.select,
            flip=param_snap.flip,
            refined_pick=param_snap.refined_pick,
            iccs_cc=quality_snap.iccs_cc if quality_snap else None,
            mccc_cc_mean=quality_snap.mccc_cc_mean if quality_snap else None,
            mccc_cc_std=quality_snap.mccc_cc_std if quality_snap else None,
            mccc_error=quality_snap.mccc_error if quality_snap else None,
            mccc_refused=quality_snap.mccc_refused if quality_snap else None,
        )


class SnapshotResults(BaseModel):
    """Full results export for a snapshot.

    Contains event-, phase- and snapshot-level header information followed by
    per-member result records. All repeated scalars (UUIDs, event details,
    MCCC RMSE) appear once in the envelope rather than being duplicated across
    every row.

    Depth is exposed in metres, matching the database column.
    """

    model_config = ConfigDict(
        frozen=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    snapshot_id: UUID = Field(title="Snapshot ID")
    snapshot_time: PydanticTimestamp = Field(title="Snapshot time")
    snapshot_comment: str | None = Field(default=None, title="Snapshot comment")
    event_id: UUID = Field(title="Event ID")
    event_time: PydanticTimestamp = Field(title="Event time")
    event_latitude: float = Field(title="Event latitude")
    event_longitude: float = Field(title="Event longitude")
    event_depth: float | None = Field(
        default=None,
        title="Event depth (m)",
        description="Event depth in metres.",
    )
    phase_name: str = Field(title="Phase")
    phase_component: str = Field(title="Component")
    mccc_rmse: PydanticTimedelta | None = Field(
        default=None,
        title="MCCC RMSE (s)",
        description="Global MCCC root-mean-square error of the phase.",
    )
    seismograms: list[SnapshotSeismogramResult] = Field(
        title="Seismograms",
        description="Per-member result records.",
    )
