"""ORM classes representing AIMBAT data stored in the database."""

import uuid
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt
from pandas import Timestamp
from pydantic.alias_generators import to_camel
from sqlalchemy import (
    CheckConstraint,
    ColumnElement,
    Index,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import class_mapper, column_property, object_session, undefer
from sqlmodel import AutoString, Field, Relationship, SQLModel, col, select
from sqlmodel._compat import SQLModelConfig

from pysmo import Sensor
from pysmo.lib.identities import ChannelIdentity, SensorIdentity, StationIdentity

from aimbat.io import DataType, read_seismogram_data, stage_seismogram_data
from aimbat.types import (
    PydanticChannelCode,
    PydanticComponent,
    PydanticPhaseName,
    PydanticPositiveTimedelta,
    PydanticTimestamp,
    SAPandasTimedelta,
    SAPandasTimestamp,
)

from ._format import RichColSpec
from ._parameters import AimbatPhaseParametersBase, AimbatSeismogramParametersBase
from ._quality import AimbatPhaseQualityBase, AimbatSeismogramQualityBase

__all__ = [
    "AimbatDataSource",
    "AimbatEvent",
    "AimbatNote",
    "AimbatPhase",
    "AimbatPhaseParameters",
    "AimbatPhaseParametersSnapshot",
    "AimbatPhaseQuality",
    "AimbatPhaseQualitySnapshot",
    "AimbatPick",
    "AimbatSeismogram",
    "AimbatSeismogramParameters",
    "AimbatSeismogramParametersSnapshot",
    "AimbatSeismogramQuality",
    "AimbatSeismogramQualitySnapshot",
    "AimbatSensor",
    "AimbatSnapshot",
    "AimbatStation",
    "AimbatTypes",
    "phase_label",
    "undefer_counts",
]


def phase_label(name: str, component: str) -> str:
    """Return a phase's name and component for display, such as `SKS (T)`."""
    return f"{name} ({component})"


class AimbatDataSource(SQLModel, table=True):
    """Logical source identifier and format of the waveform of one seismogram."""

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    # Named explicitly so `create_all` (via `create_project`) and the baseline
    # migration produce identically-named constraints.
    __table_args__ = (
        UniqueConstraint("sourcename", name="uq_aimbatdatasource_sourcename"),
        Index("ix_aimbatdatasource_seismogram_id", "seismogram_id", unique=True),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique data source ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    sourcename: str = Field(
        title="Source name",
        description=(
            "Opaque logical source identifier for the waveform data. "
            + "Uniqueness is enforced as plain string equality, not "
            + "canonicalised, so a file-based source reachable under two "
            + "different (but equivalent) path spellings is not recognised "
            + "as the same source. Callers are responsible for "
            + "canonicalising before storing."
        ),
    )
    datatype: DataType = Field(
        default=DataType.SAC,
        title="Data type",
        description="Data type of the data source.",
    )
    seismogram_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatseismogram.id",
        ondelete="CASCADE",
        title="Seismogram ID",
        description="Foreign key referencing the seismogram, one data source each.",
        schema_extra={"rich": RichColSpec(style="magenta", highlight=False)},
    )
    seismogram: "AimbatSeismogram" = Relationship(back_populates="datasource")
    "The seismogram this data source belongs to."


class AimbatPick(SQLModel, table=True):
    """The initial pick of one phase on one seismogram, as observed.

    An observation brought in by import, keyed by seismogram and phase name.
    The last writer wins, and no provenance is kept. The seismogram
    parameters of a phase member find their initial pick by this key.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "seismogram_id",
            "phase_name",
            name="uq_aimbatpick_seismogram_id_phase_name",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique pick ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    seismogram_id: uuid.UUID = Field(
        foreign_key="aimbatseismogram.id",
        ondelete="CASCADE",
        title="Seismogram ID",
        description="Foreign key referencing the seismogram picked.",
        schema_extra={"rich": RichColSpec(style="magenta", highlight=False)},
    )
    phase_name: PydanticPhaseName = Field(
        sa_type=AutoString,
        title="Phase",
        description="Name of the phase picked.",
    )
    time: PydanticTimestamp = Field(
        sa_type=SAPandasTimestamp,
        title="Time",
        description="Observed arrival time of the phase (UTC).",
    )
    seismogram: "AimbatSeismogram" = Relationship(back_populates="picks")
    "The seismogram picked."


class AimbatPhaseParameters(AimbatPhaseParametersBase, table=True):
    """Processing parameters of a phase, shared by all its members."""

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        Index("ix_aimbatphaseparameters_phase_id", "phase_id", unique=True),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique ID.",
        schema_extra={
            "rich": RichColSpec(style="yellow", no_wrap=True, highlight=False)
        },
    )
    phase_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatphase.id",
        ondelete="CASCADE",
        title="Phase ID",
        description="Foreign key referencing the phase.",
        schema_extra={
            "rich": RichColSpec(style="magenta", no_wrap=True, highlight=False)
        },
    )
    phase: "AimbatPhase" = Relationship(back_populates="parameters")
    "The phase these parameters belong to."


class AimbatPhaseQuality(AimbatPhaseQualityBase, table=True):
    """Live quality metrics of a phase.

    One record per phase, updated in place whenever MCCC runs.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (Index("ix_aimbatphasequality_phase_id", "phase_id", unique=True),)

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    phase_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatphase.id",
        ondelete="CASCADE",
        title="Phase ID",
        description="Foreign key referencing the phase.",
    )
    phase: "AimbatPhase" = Relationship(back_populates="quality")
    "The phase these quality metrics belong to."


class AimbatPhase(SQLModel, table=True):
    """One phase of one event on one component, the unit of processing.

    A processing decision, created explicitly and never by an import. Its
    members are the seismograms of its event whose channel has its component.
    Parameters, quality and snapshots belong to the phase, and so do the
    seismogram parameters of each member.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "event_id",
            "name",
            "component",
            name="uq_aimbatphase_event_id_name_component",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique phase ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    event_id: uuid.UUID = Field(
        foreign_key="aimbatevent.id",
        ondelete="CASCADE",
        title="Event ID",
        description="Foreign key referencing the event.",
        schema_extra={"rich": RichColSpec(style="magenta", highlight=False)},
    )
    name: PydanticPhaseName = Field(
        sa_type=AutoString,
        title="Name",
        description="Phase name.",
    )
    component: PydanticComponent = Field(
        sa_type=AutoString,
        title="Component",
        description="Component of the channels of the phase's members.",
    )
    event: "AimbatEvent" = Relationship(back_populates="phases")
    "The event of the phase."
    parameters: AimbatPhaseParameters = Relationship(
        back_populates="phase", cascade_delete=True, passive_deletes=True
    )
    "Processing parameters of the phase."
    quality: AimbatPhaseQuality | None = Relationship(
        back_populates="phase", cascade_delete=True, passive_deletes=True
    )
    "Live quality metrics of the phase."
    seismogram_parameters: list["AimbatSeismogramParameters"] = Relationship(
        back_populates="phase", cascade_delete=True, passive_deletes=True
    )
    "Processing state of each member of the phase."
    snapshots: list["AimbatSnapshot"] = Relationship(
        back_populates="phase", cascade_delete=True, passive_deletes=True
    )
    "Snapshots of the phase."

    if TYPE_CHECKING:
        # Column properties defined below, declared here for type checking.
        member_count: int = 0
        picked_member_count: int = 0
        snapshot_count: int = 0


class AimbatSeismogramQuality(AimbatSeismogramQualityBase, table=True):
    """Live quality metrics of one seismogram in one phase.

    One record per seismogram parameters record, updated in place whenever
    ICCS or MCCC runs.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        Index(
            "ix_aimbatseismogramquality_seismogram_parameters_id",
            "seismogram_parameters_id",
            unique=True,
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    seismogram_parameters_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatseismogramparameters.id",
        ondelete="CASCADE",
        title="Seismogram parameters ID",
        description="Foreign key referencing the seismogram's parameters in the phase.",
    )
    parameters: "AimbatSeismogramParameters" = Relationship(back_populates="quality")
    "The seismogram parameters these quality metrics belong to."


class AimbatSeismogramParameters(AimbatSeismogramParametersBase, table=True):
    """Processing state of one seismogram in one phase.

    One record for every member of a phase and for no other seismogram. The
    initial pick of the member is the `AimbatPick` of its seismogram with the
    phase's name, if there is one.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "phase_id",
            "seismogram_id",
            name="uq_aimbatseismogramparameters_phase_id_seismogram_id",
        ),
        Index("ix_aimbatseismogramparameters_seismogram_id", "seismogram_id"),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique ID.",
    )
    phase_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatphase.id",
        ondelete="CASCADE",
        title="Phase ID",
        description="Foreign key referencing the phase.",
    )
    seismogram_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatseismogram.id",
        ondelete="CASCADE",
        title="Seismogram ID",
        description="Foreign key referencing the member seismogram.",
    )
    phase: AimbatPhase = Relationship(back_populates="seismogram_parameters")
    "The phase."
    seismogram: "AimbatSeismogram" = Relationship(back_populates="parameters")
    "The member seismogram."
    quality: AimbatSeismogramQuality | None = Relationship(
        back_populates="parameters", cascade_delete=True, passive_deletes=True
    )
    "Live quality metrics of the seismogram in the phase."


class AimbatPhaseParametersSnapshot(AimbatPhaseParametersBase, table=True):
    """Frozen copy of the parameters of a phase."""

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        Index(
            "ix_aimbatphaseparameterssnapshot_snapshot_id", "snapshot_id", unique=True
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    snapshot_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatsnapshot.id",
        ondelete="CASCADE",
        title="Snapshot ID",
        description="Foreign key referencing the snapshot.",
    )
    snapshot: "AimbatSnapshot" = Relationship(
        back_populates="phase_parameters_snapshot"
    )
    "The snapshot this record belongs to."


class AimbatPhaseQualitySnapshot(AimbatPhaseQualityBase, table=True):
    """Frozen copy of the quality of a phase, with its fingerprint."""

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        Index("ix_aimbatphasequalitysnapshot_snapshot_id", "snapshot_id", unique=True),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    snapshot_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatsnapshot.id",
        ondelete="CASCADE",
        title="Snapshot ID",
        description="Foreign key referencing the snapshot.",
    )
    snapshot: "AimbatSnapshot" = Relationship(back_populates="phase_quality_snapshot")
    "The snapshot this record belongs to."


class AimbatSeismogramParametersSnapshot(AimbatSeismogramParametersBase, table=True):
    """Frozen copy of the parameters of one member of a phase.

    Keeps the member's `seismogram_id` as a plain value, without a foreign
    key, so the record outlives the seismogram. The live record it was taken
    from is found by the snapshot's phase and this `seismogram_id`.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "seismogram_id",
            name="uq_aimbatseismogramparameterssnapshot_snapshot_id_seismogram_id",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    snapshot_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatsnapshot.id",
        ondelete="CASCADE",
        title="Snapshot ID",
        description="Foreign key referencing the snapshot.",
    )
    seismogram_id: uuid.UUID = Field(
        title="Seismogram ID",
        description="ID of the member seismogram.",
    )
    snapshot: "AimbatSnapshot" = Relationship(
        back_populates="seismogram_parameters_snapshots"
    )
    "The snapshot this record belongs to."


class AimbatSeismogramQualitySnapshot(AimbatSeismogramQualityBase, table=True):
    """Frozen copy of the quality of one member of a phase, with its fingerprint.

    Keeps the member's `seismogram_id` as a plain value, without a foreign
    key, so the record outlives the seismogram.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "seismogram_id",
            name="uq_aimbatseismogramqualitysnapshot_snapshot_id_seismogram_id",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    snapshot_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatsnapshot.id",
        ondelete="CASCADE",
        title="Snapshot ID",
        description="Foreign key referencing the snapshot.",
    )
    seismogram_id: uuid.UUID = Field(
        title="Seismogram ID",
        description="ID of the member seismogram.",
    )
    snapshot: "AimbatSnapshot" = Relationship(
        back_populates="seismogram_quality_snapshots"
    )
    "The snapshot this record belongs to."


class AimbatSnapshot(SQLModel, table=True):
    """A point-in-time copy of the processing state of a phase.

    Holds no values itself. The frozen copies of the phase parameters and
    quality, and of each member's parameters and quality, hang off it.
    Initial picks are observations and are not frozen.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "phase_id", "sequence", name="uq_aimbatsnapshot_phase_id_sequence"
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4, primary_key=True, description="Unique ID."
    )
    phase_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatphase.id",
        ondelete="CASCADE",
        title="Phase ID",
        description="Foreign key referencing the phase.",
    )
    sequence: int = Field(
        title="Sequence",
        description="Monotonic per-phase counter, the definitive snapshot order.",
    )
    time: PydanticTimestamp = Field(
        default_factory=lambda: Timestamp.now("UTC"),
        sa_type=SAPandasTimestamp,
        title="Snapshot time",
        description="Timestamp when the snapshot was created.",
    )
    comment: str | None = Field(
        default=None, description="Optional comment for the snapshot."
    )
    automatic: bool = Field(
        default=False,
        description="Whether this snapshot was created automatically, by `phase add`.",
    )
    phase: AimbatPhase = Relationship(back_populates="snapshots")
    "The phase this snapshot belongs to."
    phase_parameters_snapshot: AimbatPhaseParametersSnapshot = Relationship(
        back_populates="snapshot", cascade_delete=True, passive_deletes=True
    )
    "Frozen phase parameters."
    phase_quality_snapshot: AimbatPhaseQualitySnapshot | None = Relationship(
        back_populates="snapshot", cascade_delete=True, passive_deletes=True
    )
    "Frozen phase quality."
    seismogram_parameters_snapshots: list[AimbatSeismogramParametersSnapshot] = (
        Relationship(
            back_populates="snapshot", cascade_delete=True, passive_deletes=True
        )
    )
    "Frozen parameters of each member."
    seismogram_quality_snapshots: list[AimbatSeismogramQualitySnapshot] = Relationship(
        back_populates="snapshot", cascade_delete=True, passive_deletes=True
    )
    "Frozen quality of each member."

    if TYPE_CHECKING:
        # Column properties defined below, declared here for type checking.
        seismogram_count: int = 0
        selected_seismogram_count: int = 0
        flipped_seismogram_count: int = 0


class AimbatSeismogram(SQLModel, table=True):
    """One recording of one event at one station.

    An observation. Holds timing information (`begin_time`, `delta`) and a
    reference to the waveform data source. The waveform samples are not
    stored on this model. They are read from that data source on demand.
    Its event and station never change.

    Reading `data` returns a read-only array. Assigning `data` stages the
    write in a per-session buffer and flushes it to the data source when the
    owning session commits (and discards it on rollback), mirroring how ORM
    column changes persist. Reads through the same session see the staged
    value before the commit, and other sessions do not. In-place mutation
    (`seis.data[:] = ...`) is not supported. Assigning `data` on an instance
    attached to no session is refused.

    Exposes the pysmo [`Seismogram`][pysmo.Seismogram] interface directly
    (`begin_time`, `delta`, `data`, `end_time`). Initial picks are in
    `picks`, and the processing state of each phase the seismogram is a
    member of is in `parameters`.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
        ignored_types=(hybrid_property,),
    )

    __table_args__ = (
        UniqueConstraint(
            "sensor_id",
            "event_id",
            "channel_code",
            name="uq_aimbatseismogram_sensor_id_event_id_channel_code",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique seismogram ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    begin_time: PydanticTimestamp = Field(
        sa_type=SAPandasTimestamp,
        title="Begin time",
        description="Start time of the seismogram.",
    )
    delta: PydanticPositiveTimedelta = Field(
        sa_type=SAPandasTimedelta,
        title="Sampling interval",
        description="Sampling interval.",
    )
    datasource: AimbatDataSource = Relationship(
        back_populates="seismogram", cascade_delete=True, passive_deletes=True
    )
    "Data source for the seismogram waveform."
    sensor_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatsensor.id",
        ondelete="CASCADE",
        title="Sensor ID",
        description="Foreign key referencing the recording sensor.",
    )
    sensor: "AimbatSensor" = Relationship(
        back_populates="seismograms", sa_relationship_kwargs={"lazy": "joined"}
    )
    "The sensor that recorded this seismogram."
    channel_code: PydanticChannelCode = Field(
        sa_type=AutoString,
        title="Channel code",
        description="Channel code (e.g. BHZ). The last character is the component.",
    )
    event_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatevent.id",
        ondelete="CASCADE",
        title="Event ID",
        description="Foreign key referencing the event.",
    )
    event: "AimbatEvent" = Relationship(back_populates="seismograms")
    "The event this seismogram belongs to."
    picks: list[AimbatPick] = Relationship(
        back_populates="seismogram", cascade_delete=True, passive_deletes=True
    )
    "Initial picks on this seismogram, one per phase name."
    parameters: list[AimbatSeismogramParameters] = Relationship(
        back_populates="seismogram", cascade_delete=True, passive_deletes=True
    )
    "Processing state of this seismogram, one per phase it is a member of."

    @property
    def station(self) -> "AimbatStation":
        """The station of the recording sensor."""
        return self.sensor.station

    @property
    def channel(self) -> ChannelIdentity:
        """Identity of the channel this seismogram was recorded on."""
        return ChannelIdentity(
            sensor=self.sensor.identity, channel_code=self.channel_code
        )

    @hybrid_property
    def component(self) -> str:
        """Component of the channel code (Z, N, E, 1, 2, R, T, ...)."""
        return self.channel_code[-1]

    @component.inplace.expression
    @classmethod
    def _component_expression(cls) -> ColumnElement[str]:
        # The third character is the last: `PydanticChannelCode` has three.
        return func.substr(col(cls.channel_code), 3, 1)

    if TYPE_CHECKING:
        # `data` and `end_time` are provided at runtime by the properties in
        # the `else` branch, and declared here so type checkers see them as
        # attributes of the model.
        data: npt.NDArray[np.floating] = np.array([])

        @property
        def end_time(self) -> Timestamp: ...

    else:

        @property
        def end_time(self) -> Timestamp:
            """End time of the seismogram, derived from begin_time, delta, and data length.

            A plain property rather than a `computed_field`: evaluating it reads
            the full waveform to count samples, so it must not be pulled into
            `model_dump()` / serialisation. Matches `pysmo.Seismogram.end_time`.
            """
            if len(self.data) == 0:
                return self.begin_time
            return self.begin_time + self.delta * (len(self.data) - 1)

        @property
        def data(self) -> npt.NDArray[np.floating]:
            """Seismogram waveform data as a read-only array.

            Assigning to this attribute stages the write, which reaches the
            data source when the owning session commits (see the class
            docstring).

            In-place mutation (`seis.data[:] = ...`) is not supported. The
            setter has no way to intercept a slice assignment on the array it
            already returned, so NumPy raises its own `ValueError:
            assignment destination is read-only` rather than a message
            specific to this class. A change is made by assigning a new array
            to `seis.data`.
            """
            if self.datasource is None:
                raise ValueError("Expected a valid datasource name, got None.")
            return read_seismogram_data(
                self.datasource.sourcename,
                self.datasource.datatype,
                object_session(self),
            )

        @data.setter
        def data(self, value: npt.NDArray[np.floating]) -> None:
            if self.datasource is None:
                raise ValueError("Expected a valid datasource name, got None.")
            stage_seismogram_data(
                object_session(self),
                self.datasource.sourcename,
                self.datasource.datatype,
                value,
            )


class AimbatSensor(SQLModel, table=True):
    """A sensor of a station, identified by the station and its location code.

    Holds the sensor's own location, elevation and depth, which may differ
    from its station's. Satisfies the pysmo [`Sensor`][pysmo.Sensor]
    protocol.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "station_id",
            "location_code",
            name="uq_aimbatsensor_station_id_location_code",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique sensor ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    station_id: uuid.UUID = Field(
        default=None,
        foreign_key="aimbatstation.id",
        ondelete="CASCADE",
        title="Station ID",
        description="Foreign key referencing the station of the sensor.",
    )
    station: "AimbatStation" = Relationship(
        back_populates="sensors", sa_relationship_kwargs={"lazy": "joined"}
    )
    "The station of this sensor."
    location_code: str = Field(
        title="Location code",
        description="SEED location code, empty if the sensor has none.",
    )
    latitude: float = Field(title="Latitude", description="Sensor latitude in degrees.")
    longitude: float = Field(
        title="Longitude", description="Sensor longitude in degrees."
    )
    elevation: float | None = Field(
        default=None,
        title="Elevation",
        description="Elevation of the sensor itself in metres.",
    )
    depth: float | None = Field(
        default=None,
        title="Depth",
        description="Depth of the sensor below the local ground surface in metres.",
    )
    seismograms: list[AimbatSeismogram] = Relationship(
        back_populates="sensor", cascade_delete=True, passive_deletes=True
    )
    "Seismograms recorded by this sensor."

    @property
    def identity(self) -> SensorIdentity:
        """Identity of the sensor."""
        return SensorIdentity(
            station=self.station.identity, location_code=self.location_code
        )

    @classmethod
    def from_sensor(cls, sensor: Sensor) -> "AimbatSensor":
        """Build an unsaved sensor, with a new station, from a pysmo sensor.

        Raises:
            ValidationError: If a value is not valid.
        """
        station = AimbatStation.model_validate(
            {
                "network_code": sensor.station.identity.network_code,
                "station_code": sensor.station.identity.station_code,
                "latitude": sensor.station.latitude,
                "longitude": sensor.station.longitude,
                "elevation": sensor.station.elevation,
            }
        )
        new = cls.model_validate(
            {
                "location_code": sensor.identity.location_code,
                "latitude": sensor.latitude,
                "longitude": sensor.longitude,
                "elevation": sensor.elevation,
                "depth": sensor.depth,
            }
        )
        new.station = station
        return new

    if TYPE_CHECKING:
        # Column properties defined below, declared here for type checking.
        seismogram_count: int = 0
        event_count: int = 0


class AimbatStation(SQLModel, table=True):
    """A station, identified by its network and station codes.

    Its location is nominal: the first data source that names the station
    sets it. The sensors of the station hold their own locations. Satisfies
    the pysmo [`Station`][pysmo.Station] protocol.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "network_code",
            "station_code",
            name="uq_aimbatstation_network_code_station_code",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique station ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    network_code: str = Field(title="Network code", description="SEED network code.")
    station_code: str = Field(title="Station code", description="SEED station code.")
    latitude: float = Field(
        title="Latitude", description="Station latitude in degrees."
    )
    longitude: float = Field(
        title="Longitude", description="Station longitude in degrees."
    )
    elevation: float | None = Field(
        default=None,
        title="Elevation",
        description="Elevation of the local ground surface at the station in metres.",
    )
    sensors: list[AimbatSensor] = Relationship(
        back_populates="station", cascade_delete=True, passive_deletes=True
    )
    "Sensors of this station."
    # Reads through the sensor table as if it were an association table, which
    # it is not; the joins are explicit so later foreign keys cannot change them.
    seismograms: list[AimbatSeismogram] = Relationship(
        sa_relationship_kwargs={
            "secondary": "aimbatsensor",
            "primaryjoin": "AimbatStation.id == AimbatSensor.station_id",
            "secondaryjoin": "AimbatSensor.id == AimbatSeismogram.sensor_id",
            "viewonly": True,
        }
    )
    """Seismograms recorded by the sensors of this station.

    View-only: once loaded, it does not follow seismograms added or moved in
    the same session. A query sees the current rows.
    """

    @property
    def identity(self) -> StationIdentity:
        """Identity of the station."""
        return StationIdentity(
            network_code=self.network_code, station_code=self.station_code
        )

    if TYPE_CHECKING:
        # Column properties defined below, declared here for type checking.
        sensor_count: int = 0
        seismogram_count: int = 0
        event_count: int = 0


class AimbatEvent(SQLModel, table=True):
    """Seismic event with origin time, location, and depth."""

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        title="ID",
        description="Unique event ID.",
        schema_extra={"rich": RichColSpec(style="yellow", highlight=False)},
    )
    time: PydanticTimestamp = Field(
        unique=True,
        sa_type=SAPandasTimestamp,
        title="Time",
        description="Event origin time (UTC).",
    )
    latitude: float = Field(title="Latitude", description="Event latitude in degrees.")
    longitude: float = Field(
        title="Longitude", description="Event longitude in degrees."
    )
    depth: float | None = Field(
        default=None, title="Depth", description="Event depth in metres."
    )
    seismograms: list[AimbatSeismogram] = Relationship(
        back_populates="event", cascade_delete=True, passive_deletes=True
    )
    "Seismograms of this event."
    phases: list[AimbatPhase] = Relationship(
        back_populates="event", cascade_delete=True, passive_deletes=True
    )
    "Phases of this event."

    if TYPE_CHECKING:
        # Column properties defined below, declared here for type checking.
        seismogram_count: int = 0
        station_count: int = 0
        phase_count: int = 0
        snapshot_count: int = 0


# ----------------------------------------------------------------------------
# Column properties
#
# Each of these is a correlated scalar subquery, and all are `deferred` so
# that they are left out of an ordinary SELECT of the owning model. Reading
# one on a loaded instance emits its subquery on its own, so the paths that
# render counts for many rows (the `dump_*_table` functions feeding the read
# models) undefer them to keep that a single query.
# ----------------------------------------------------------------------------

AimbatEvent.seismogram_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogram.id)))
    .where(col(AimbatSeismogram.event_id) == col(AimbatEvent.id))
    .correlate_except(AimbatSeismogram)
    .scalar_subquery(),
    deferred=True,
)
"Number of seismograms for this event."

AimbatEvent.station_count = column_property(  # type: ignore[assignment]
    select(func.count(func.distinct(col(AimbatSensor.station_id))))
    .join(AimbatSeismogram, col(AimbatSeismogram.sensor_id) == col(AimbatSensor.id))
    .where(col(AimbatSeismogram.event_id) == col(AimbatEvent.id))
    .correlate_except(AimbatSeismogram, AimbatSensor)
    .scalar_subquery(),
    deferred=True,
)
"Number of unique stations for this event."

AimbatEvent.snapshot_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSnapshot.id)))
    .join(AimbatPhase, col(AimbatPhase.id) == col(AimbatSnapshot.phase_id))
    .where(col(AimbatPhase.event_id) == col(AimbatEvent.id))
    .correlate_except(AimbatSnapshot, AimbatPhase)
    .scalar_subquery(),
    deferred=True,
)
"Number of snapshots of all phases of this event."

AimbatEvent.phase_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatPhase.id)))
    .where(col(AimbatPhase.event_id) == col(AimbatEvent.id))
    .correlate_except(AimbatPhase)
    .scalar_subquery(),
    deferred=True,
)
"Number of phases of this event."

AimbatPhase.member_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogramParameters.id)))
    .where(col(AimbatSeismogramParameters.phase_id) == col(AimbatPhase.id))
    .correlate_except(AimbatSeismogramParameters)
    .scalar_subquery(),
    deferred=True,
)
"Number of members of this phase."

AimbatPhase.picked_member_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogramParameters.id)))
    .join(
        AimbatPick,
        col(AimbatPick.seismogram_id) == col(AimbatSeismogramParameters.seismogram_id),
    )
    .where(
        (col(AimbatSeismogramParameters.phase_id) == col(AimbatPhase.id))
        & (col(AimbatPick.phase_name) == col(AimbatPhase.name))
    )
    .correlate_except(AimbatSeismogramParameters, AimbatPick)
    .scalar_subquery(),
    deferred=True,
)
"Number of members of this phase that have an initial pick."

AimbatPhase.snapshot_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSnapshot.id)))
    .where(col(AimbatSnapshot.phase_id) == col(AimbatPhase.id))
    .correlate_except(AimbatSnapshot)
    .scalar_subquery(),
    deferred=True,
)
"Number of snapshots of this phase."

AimbatStation.sensor_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSensor.id)))
    .where(col(AimbatSensor.station_id) == col(AimbatStation.id))
    .correlate_except(AimbatSensor)
    .scalar_subquery(),
    deferred=True,
)
"Number of sensors of this station."

AimbatStation.seismogram_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogram.id)))
    .join(AimbatSensor, col(AimbatSeismogram.sensor_id) == col(AimbatSensor.id))
    .where(col(AimbatSensor.station_id) == col(AimbatStation.id))
    .correlate_except(AimbatSeismogram, AimbatSensor)
    .scalar_subquery(),
    deferred=True,
)
"Number of seismograms recorded at this station."

AimbatStation.event_count = column_property(  # type: ignore[assignment]
    select(func.count(func.distinct(col(AimbatSeismogram.event_id))))
    .join(AimbatSensor, col(AimbatSeismogram.sensor_id) == col(AimbatSensor.id))
    .where(col(AimbatSensor.station_id) == col(AimbatStation.id))
    .correlate_except(AimbatSeismogram, AimbatSensor)
    .scalar_subquery(),
    deferred=True,
)
"Number of unique events recorded at this station."

AimbatSensor.seismogram_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogram.id)))
    .where(col(AimbatSeismogram.sensor_id) == col(AimbatSensor.id))
    .correlate_except(AimbatSeismogram)
    .scalar_subquery(),
    deferred=True,
)
"Number of seismograms recorded by this sensor."

AimbatSensor.event_count = column_property(  # type: ignore[assignment]
    select(func.count(func.distinct(col(AimbatSeismogram.event_id))))
    .where(col(AimbatSeismogram.sensor_id) == col(AimbatSensor.id))
    .correlate_except(AimbatSeismogram)
    .scalar_subquery(),
    deferred=True,
)
"Number of unique events recorded by this sensor."

AimbatSnapshot.seismogram_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogramParametersSnapshot.id)))
    .where(
        col(AimbatSeismogramParametersSnapshot.snapshot_id) == col(AimbatSnapshot.id)
    )
    .correlate_except(AimbatSeismogramParametersSnapshot)
    .scalar_subquery(),
    deferred=True,
)
"Number of members frozen in this snapshot."

AimbatSnapshot.selected_seismogram_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogramParametersSnapshot.id)))
    .where(
        (col(AimbatSeismogramParametersSnapshot.snapshot_id) == col(AimbatSnapshot.id))
        & col(AimbatSeismogramParametersSnapshot.select).is_(True)
    )
    .correlate_except(AimbatSeismogramParametersSnapshot)
    .scalar_subquery(),
    deferred=True,
)
"Number of members frozen in this snapshot that are selected."

AimbatSnapshot.flipped_seismogram_count = column_property(  # type: ignore[assignment]
    select(func.count(col(AimbatSeismogramParametersSnapshot.id)))
    .where(
        (col(AimbatSeismogramParametersSnapshot.snapshot_id) == col(AimbatSnapshot.id))
        & col(AimbatSeismogramParametersSnapshot.flip).is_(True)
    )
    .correlate_except(AimbatSeismogramParametersSnapshot)
    .scalar_subquery(),
    deferred=True,
)
"Number of members frozen in this snapshot that are flipped."


def undefer_counts(model_class: type[SQLModel]) -> tuple[Any, ...]:
    """Loader options that fetch `model_class`'s count columns in the main query.

    Pass these to `select(...).options(...)` in a path that renders counts for
    many rows. Without them each count is a query of its own, per row.

    The options are read off the mapper rather than listed here, so a count
    added later reaches every table-rendering path without any of them being
    touched.
    """
    return tuple(
        undefer(getattr(model_class, prop.key))
        for prop in class_mapper(model_class).column_attrs
        if prop.deferred
    )


class AimbatNote(SQLModel, table=True):
    """Free-text Markdown note attached to an event, station, seismogram, or snapshot.

    Exactly one of the four foreign keys is set per record (a check
    constraint), and at most one note exists per parent record (partial
    unique indexes). Deleting the parent record deletes the note.
    """

    model_config = SQLModelConfig(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    __table_args__ = (
        CheckConstraint(
            (
                "(CASE WHEN event_id IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN "
                + "station_id IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN seismogram_id "
                + "IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN snapshot_id IS NOT NULL "
                + "THEN 1 ELSE 0 END) = 1"
            ),
            name="aimbat_note_exactly_one_parent",
        ),
        Index(
            "ix_aimbatnote_event_id",
            "event_id",
            unique=True,
            sqlite_where=text("event_id IS NOT NULL"),
        ),
        Index(
            "ix_aimbatnote_station_id",
            "station_id",
            unique=True,
            sqlite_where=text("station_id IS NOT NULL"),
        ),
        Index(
            "ix_aimbatnote_seismogram_id",
            "seismogram_id",
            unique=True,
            sqlite_where=text("seismogram_id IS NOT NULL"),
        ),
        Index(
            "ix_aimbatnote_snapshot_id",
            "snapshot_id",
            unique=True,
            sqlite_where=text("snapshot_id IS NOT NULL"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        description="Unique note ID.",
    )
    content: str = Field(
        default="",
        description="Note content in Markdown format.",
    )
    event_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="aimbatevent.id",
        ondelete="CASCADE",
        description="Foreign key referencing the parent event.",
    )
    station_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="aimbatstation.id",
        ondelete="CASCADE",
        description="Foreign key referencing the parent station.",
    )
    seismogram_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="aimbatseismogram.id",
        ondelete="CASCADE",
        description="Foreign key referencing the parent seismogram.",
    )
    snapshot_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="aimbatsnapshot.id",
        ondelete="CASCADE",
        description="Foreign key referencing the parent snapshot.",
    )


type AimbatTypes = (
    AimbatDataSource
    | AimbatNote
    | AimbatStation
    | AimbatSensor
    | AimbatEvent
    | AimbatPhase
    | AimbatPhaseParameters
    | AimbatPhaseQuality
    | AimbatPick
    | AimbatSeismogram
    | AimbatSeismogramParameters
    | AimbatSeismogramQuality
    | AimbatSnapshot
    | AimbatPhaseParametersSnapshot
    | AimbatPhaseQualitySnapshot
    | AimbatSeismogramParametersSnapshot
    | AimbatSeismogramQualitySnapshot
)
"""Union of all AIMBAT models that exist in the database."""
