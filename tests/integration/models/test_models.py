"""Validation, time round trips and count columns of the AIMBAT models.

Keys and cascades are in `test_phase_model.py`.
"""

from collections.abc import Callable
from datetime import UTC

import pytest
from pandas import Timedelta, Timestamp
from pydantic import ValidationError
from sqlalchemy import event, inspect
from sqlalchemy.orm import ColumnProperty
from sqlmodel import Session, SQLModel, select

from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseParameters,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSnapshot,
    AimbatStation,
    undefer_counts,
)
from aimbat.models._parameters import (
    AimbatPhaseParametersBase,
    AimbatSeismogramParametersBase,
)


def _make_event(session: Session) -> AimbatEvent:
    ev = AimbatEvent.model_validate(
        {
            "time": Timestamp("2010-02-27T06:34:14", tz=UTC),
            "latitude": -36.12,
            "longitude": -72.90,
            "depth": 22.9,
        }
    )
    session.add(ev)
    session.flush()
    return ev


def _make_seismogram(
    session: Session, ev: AimbatEvent | None = None
) -> AimbatSeismogram:
    ev = ev or _make_event(session)
    station = AimbatStation.model_validate(
        {
            "name": "AAK",
            "network": "II",
            "location": "00",
            "channel": "BHZ",
            "latitude": 42.63,
            "longitude": 74.49,
        }
    )
    session.add(station)
    session.flush()
    seismogram = AimbatSeismogram.model_validate(
        {
            "begin_time": Timestamp("2010-02-27T06:40:00", tz=UTC),
            "delta": Timedelta(seconds=0.05),
            "event_id": ev.id,
            "station_id": station.id,
        }
    )
    session.add(seismogram)
    session.flush()
    return seismogram


def _make_phase_parameters(session: Session) -> AimbatPhaseParameters:
    phase = AimbatPhase.model_validate(
        {"event_id": _make_event(session).id, "name": "P", "component": "Z"}
    )
    session.add(phase)
    session.flush()
    parameters = AimbatPhaseParameters.model_validate({"phase_id": phase.id})
    session.add(parameters)
    session.flush()
    return parameters


def _record_statements(session: Session, run: Callable[[], object]) -> list[str]:
    statements: list[str] = []

    def _record(*args: object) -> None:
        statements.append(str(args[2]))

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", _record)
    try:
        run()
    finally:
        event.remove(bind, "before_cursor_execute", _record)
    return statements


class TestEventValidation:
    def test_time_accepts_a_string(self) -> None:
        ev = AimbatEvent.model_validate(
            {"time": "2010-02-27T06:34:14+00:00", "latitude": 0.0, "longitude": 0.0}
        )
        assert isinstance(ev.time, Timestamp)

    def test_rejects_an_invalid_time(self) -> None:
        with pytest.raises(ValidationError):
            AimbatEvent.model_validate(
                {"time": "not-a-date", "latitude": 0.0, "longitude": 0.0}
            )


class TestPhaseParametersValidation:
    @pytest.mark.parametrize(
        "values",
        [
            {"min_cc": 1.5},
            {"min_cc": -0.1},
            {"window_pre": Timedelta(seconds=5)},
            {"window_post": Timedelta(seconds=-5)},
            {"ramp_width": -0.1},
            {"bandpass_fmin": 0},
            {"bandpass_fmin": 2.0, "bandpass_fmax": 1.0},
            {"bandpass_fmin": 1.0, "bandpass_fmax": 1.0},
        ],
        ids=str,
    )
    def test_rejected(self, values: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            AimbatPhaseParametersBase.model_validate(values)
        with pytest.raises(ValidationError):
            AimbatPhaseParameters.model_validate(values)

    def test_defaults(self, patched_session: Session) -> None:
        parameters = _make_phase_parameters(patched_session)
        patched_session.commit()
        patched_session.refresh(parameters)
        assert parameters.completed is False
        assert 0 <= parameters.min_cc <= 1
        assert parameters.window_pre < Timedelta(0) < parameters.window_post


class TestSeismogramValidation:
    def test_parameter_defaults(self) -> None:
        defaults = AimbatSeismogramParametersBase()
        assert defaults.select is True
        assert defaults.flip is False
        assert defaults.refined_pick is None

    def test_delta_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            AimbatSeismogram.model_validate(
                {
                    "begin_time": Timestamp("2010-01-01", tz=UTC),
                    "delta": Timedelta(seconds=-1),
                }
            )

    def test_refined_pick_must_be_timezone_aware(self) -> None:
        with pytest.raises(ValidationError):
            AimbatSeismogramParameters.model_validate(
                {"refined_pick": Timestamp("2010-01-01")}
            )


class TestTimeRoundTrips:
    def test_timestamps(self, patched_session: Session) -> None:
        seismogram = _make_seismogram(patched_session)
        patched_session.commit()
        patched_session.expire_all()
        reloaded = patched_session.get_one(AimbatSeismogram, seismogram.id)
        assert reloaded.begin_time == Timestamp("2010-02-27T06:40:00", tz=UTC)
        assert reloaded.event.time == Timestamp("2010-02-27T06:34:14", tz=UTC)

    def test_timedeltas(self, patched_session: Session) -> None:
        parameters = _make_phase_parameters(patched_session)
        parameters.window_pre = Timedelta(seconds=-12.5)
        parameters.window_post = Timedelta(seconds=17.25)
        phase = patched_session.get_one(AimbatPhase, parameters.phase_id)
        seismogram = _make_seismogram(patched_session, phase.event)
        patched_session.commit()
        patched_session.expire_all()
        stored = patched_session.exec(select(AimbatPhaseParameters)).one()
        assert stored.window_pre == Timedelta(seconds=-12.5)
        assert stored.window_post == Timedelta(seconds=17.25)
        reloaded = patched_session.get_one(AimbatSeismogram, seismogram.id)
        assert reloaded.delta == Timedelta(seconds=0.05)

    def test_timedelta_column_reads_a_bare_number_as_seconds(
        self, patched_session: Session
    ) -> None:
        """An unvalidated bare number is stored as seconds, not nanoseconds."""
        seismogram = _make_seismogram(patched_session)
        seismogram.delta = 0.05  # type: ignore[assignment]
        patched_session.commit()
        patched_session.expire_all()
        reloaded = patched_session.get_one(AimbatSeismogram, seismogram.id)
        assert reloaded.delta == Timedelta(seconds=0.05)


class TestCountColumns:
    """The mapped count properties match the stubs declared for type checkers."""

    @pytest.mark.parametrize(
        "model, expected",
        [
            (
                AimbatEvent,
                {"seismogram_count", "station_count", "phase_count", "snapshot_count"},
            ),
            (AimbatStation, {"seismogram_count", "event_count"}),
            (AimbatPhase, {"member_count", "picked_member_count", "snapshot_count"}),
            (
                AimbatSnapshot,
                {
                    "seismogram_count",
                    "selected_seismogram_count",
                    "flipped_seismogram_count",
                },
            ),
        ],
        ids=lambda value: getattr(value, "__name__", ""),
    )
    def test_mapped_count_properties(
        self, model: type[SQLModel], expected: set[str]
    ) -> None:
        columns = set(model.__table__.columns.keys())  # type: ignore[attr-defined]
        derived = {
            prop.key
            for prop in inspect(model).iterate_properties
            if isinstance(prop, ColumnProperty) and prop.key not in columns
        }
        assert derived == expected
        for name in expected:
            assert hasattr(model, name)

    def test_left_out_of_an_ordinary_select(self, patched_session: Session) -> None:
        _make_event(patched_session)
        statements = _record_statements(
            patched_session, lambda: patched_session.exec(select(AimbatEvent)).all()
        )
        assert statements
        assert not any("count(" in s.lower() for s in statements)

    def test_undeferred_in_the_same_query(self, patched_session: Session) -> None:
        _make_event(patched_session)
        statements = _record_statements(
            patched_session,
            lambda: patched_session.exec(
                select(AimbatEvent).options(*undefer_counts(AimbatEvent))
            ).all(),
        )
        assert len(statements) == 1
        assert statements[0].lower().count("count(") == 4
