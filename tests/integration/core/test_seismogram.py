"""Seismograms and their parameters in a phase."""

import uuid

import matplotlib.dates as mdates
import pytest
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from pandas import Timedelta
from project_db import first
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import (
    NoInitialPickError,
    add_phase,
    create_iccs_instance,
    delete_pick,
    delete_seismogram,
    dump_phase_table,
    dump_seismogram_parameter_table,
    dump_seismogram_table,
    initial_picks,
    reset_seismogram_parameters,
    set_seismogram_parameters,
    set_seismogram_picks,
)
from aimbat.core._validity import Validity
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatStation,
)
from aimbat.models._parameters import AimbatSeismogramParametersBase
from aimbat.plot import plot_seismograms
from aimbat.types import SeismogramParameter


def _members(phase: AimbatPhase, count: int = 2) -> list[AimbatSeismogramParameters]:
    return list(phase.seismogram_parameters[:count])


def _stored_member(
    session: Session, phase_id: uuid.UUID, seismogram_id: uuid.UUID
) -> AimbatSeismogramParameters:
    return session.exec(
        select(AimbatSeismogramParameters)
        .where(AimbatSeismogramParameters.phase_id == phase_id)
        .where(AimbatSeismogramParameters.seismogram_id == seismogram_id)
    ).one()


def _drop_initial_pick(
    session: Session, phase: AimbatPhase, member: AimbatSeismogramParameters
) -> None:
    pick = session.exec(
        select(AimbatPick)
        .where(AimbatPick.seismogram_id == member.seismogram_id)
        .where(AimbatPick.phase_name == phase.name)
    ).one()
    delete_pick(session, pick.id)


class TestDeleteSeismogram:
    def test_survivors_cc_becomes_stale(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        create_iccs_instance(loaded_session, loaded_phase)
        victim, survivor = (m.seismogram_id for m in _members(loaded_phase))

        delete_seismogram(loaded_session, victim)

        assert loaded_session.get(AimbatSeismogram, victim) is None
        assert not Validity.read(loaded_session, loaded_phase.id).iccs_cc(
            loaded_phase.id, survivor
        )

    def test_unknown_seismogram_raises(self, loaded_session: Session) -> None:
        with pytest.raises(NoResultFound):
            delete_seismogram(loaded_session, uuid.uuid4())


class TestSetSeismogramParameters:
    def test_sets_several_members(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        members = _members(loaded_phase)
        set_seismogram_parameters(
            loaded_session,
            loaded_phase.id,
            [m.seismogram_id for m in members],
            {SeismogramParameter.FLIP: True, SeismogramParameter.SELECT: False},
        )
        assert all(m.flip and not m.select for m in members)

    def test_invalid_value_changes_nothing(self, loaded_engine: Engine) -> None:
        with Session(loaded_engine) as session:
            event_id = session.exec(select(AimbatEvent.id)).first()
            assert event_id is not None
            phase = add_phase(session, event_id, "P", "Z")
            session.commit()
            phase_id = phase.id
            ids = [m.seismogram_id for m in _members(phase)]
            with pytest.raises(ValidationError):
                set_seismogram_parameters(
                    session, phase_id, ids, {SeismogramParameter.FLIP: "maybe"}
                )
        with Session(loaded_engine) as session:
            assert not any(_stored_member(session, phase_id, sid).flip for sid in ids)

    def test_seismogram_outside_the_phase_changes_nothing(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        member = _members(loaded_phase, 1)[0]
        stranger = loaded_session.exec(
            select(AimbatSeismogram.id).where(
                AimbatSeismogram.event_id != loaded_phase.event_id
            )
        ).first()
        assert stranger is not None
        with pytest.raises(NoResultFound, match=str(stranger)):
            set_seismogram_parameters(
                loaded_session,
                loaded_phase.id,
                [member.seismogram_id, stranger],
                {SeismogramParameter.FLIP: True},
            )
        assert member.flip is False

    @pytest.mark.parametrize(
        ("name", "value"),
        [(SeismogramParameter.SELECT, False), (SeismogramParameter.FLIP, True)],
    )
    def test_member_without_an_initial_pick_changes_nothing(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        name: SeismogramParameter,
        value: bool,
    ) -> None:
        picked, unpicked = _members(loaded_phase)
        _drop_initial_pick(loaded_session, loaded_phase, unpicked)
        with pytest.raises(NoInitialPickError, match=str(unpicked.seismogram_id)):
            set_seismogram_parameters(
                loaded_session,
                loaded_phase.id,
                [picked.seismogram_id, unpicked.seismogram_id],
                {name: value},
            )
        assert (picked.select, picked.flip) == (True, False)
        assert (unpicked.select, unpicked.flip) == (True, False)

    def test_member_without_an_initial_pick_takes_a_refined_pick(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        member = _members(loaded_phase, 1)[0]
        time = initial_picks(loaded_session, loaded_phase)[member.seismogram_id]
        _drop_initial_pick(loaded_session, loaded_phase, member)
        set_seismogram_parameters(
            loaded_session,
            loaded_phase.id,
            [member.seismogram_id],
            {SeismogramParameter.REFINED_PICK: time},
        )
        assert member.refined_pick == time


class TestSetSeismogramPicks:
    def test_sets_each_refined_pick(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        initial = initial_picks(loaded_session, loaded_phase)
        members = _members(loaded_phase)
        picks = {
            m.seismogram_id: initial[m.seismogram_id] + Timedelta(seconds=i + 1)
            for i, m in enumerate(members)
        }
        set_seismogram_picks(loaded_session, loaded_phase.id, picks)
        assert {m.seismogram_id: m.refined_pick for m in members} == picks

    def test_unknown_seismogram_changes_nothing(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        member = _members(loaded_phase, 1)[0]
        time = initial_picks(loaded_session, loaded_phase)[member.seismogram_id]
        unknown = uuid.uuid4()
        with pytest.raises(NoResultFound, match=str(unknown)):
            set_seismogram_picks(
                loaded_session,
                loaded_phase.id,
                {member.seismogram_id: time + Timedelta(seconds=1), unknown: time},
            )
        assert member.refined_pick is None


class TestResetSeismogramParameters:
    def test_restores_the_defaults(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        member = _members(loaded_phase, 1)[0]
        time = initial_picks(loaded_session, loaded_phase)[member.seismogram_id]
        set_seismogram_parameters(
            loaded_session,
            loaded_phase.id,
            [member.seismogram_id],
            {
                SeismogramParameter.FLIP: True,
                SeismogramParameter.SELECT: False,
                SeismogramParameter.REFINED_PICK: time,
            },
        )
        reset_seismogram_parameters(
            loaded_session, loaded_phase.id, [member.seismogram_id]
        )
        defaults = AimbatSeismogramParametersBase()
        for name in AimbatSeismogramParametersBase.model_fields:
            assert getattr(member, name) == getattr(defaults, name)

    def test_unknown_seismogram_raises(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        with pytest.raises(NoResultFound):
            reset_seismogram_parameters(loaded_session, loaded_phase.id, [uuid.uuid4()])

    def test_member_without_an_initial_pick_is_reset(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        member = _members(loaded_phase, 1)[0]
        set_seismogram_parameters(
            loaded_session,
            loaded_phase.id,
            [member.seismogram_id],
            {SeismogramParameter.FLIP: True},
        )
        _drop_initial_pick(loaded_session, loaded_phase, member)
        reset_seismogram_parameters(
            loaded_session, loaded_phase.id, [member.seismogram_id]
        )
        assert member.flip is False


class TestTables:
    def test_seismogram_table(self, loaded_session: Session) -> None:
        assert dump_seismogram_table(loaded_session)

    def test_member_table(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        rows = dump_seismogram_parameter_table(
            loaded_session, loaded_phase.id, from_read_model=True
        )
        assert len(rows) == len(loaded_phase.seismogram_parameters)
        assert all(row["initial_pick"] is not None for row in rows)

    def test_member_table_of_several_phases(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        """Rows name their phase, and quality is checked per phase."""
        other_event = loaded_session.exec(
            select(AimbatEvent).where(AimbatEvent.id != loaded_phase.event_id)
        ).first()
        assert other_event is not None
        add_phase(loaded_session, loaded_phase.event_id, "pP", "Z")
        add_phase(loaded_session, other_event.id, "P", "Z")
        create_iccs_instance(loaded_session, loaded_phase)
        loaded_phase.parameters.window_post += Timedelta(seconds=1)
        loaded_session.flush()

        def labels(rows: list[dict[str, object]]) -> set[tuple[object, ...]]:
            return {(r["event_time"], r["phase_name"], r["component"]) for r in rows}

        rows = dump_seismogram_parameter_table(
            loaded_session, event_id=loaded_phase.event_id, from_read_model=True
        )
        assert len({t for t, _, _ in labels(rows)}) == 1
        assert {(p, c) for _, p, c in labels(rows)} == {("P", "Z"), ("pP", "Z")}
        every = dump_seismogram_parameter_table(loaded_session, from_read_model=True)
        assert len(labels(every)) == 3
        assert all(r["iccs_cc"] is None for r in every)

        create_iccs_instance(loaded_session, loaded_phase)
        every = dump_seismogram_parameter_table(loaded_session, from_read_model=True)
        valid = {r["phase_id"] for r in every if r["iccs_cc"] is not None}
        assert valid == {str(loaded_phase.id)}

    def test_member_without_an_initial_pick_is_listed(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        member = loaded_phase.seismogram_parameters[0]
        _drop_initial_pick(loaded_session, loaded_phase, member)

        members = dump_seismogram_parameter_table(
            loaded_session, loaded_phase.id, from_read_model=True
        )
        assert len(members) == len(loaded_phase.seismogram_parameters)
        (row,) = (r for r in members if r["seismogram_id"] == str(member.seismogram_id))
        assert row["initial_pick"] is None
        assert row["select"] is None
        assert row["flip"] is None

        seismograms = dump_seismogram_table(
            loaded_session, from_read_model=True, event_id=loaded_phase.event_id
        )
        (row,) = (r for r in seismograms if r["id"] == str(member.seismogram_id))
        assert loaded_phase.name not in row["picks"].split(", ")

        (row,) = dump_phase_table(
            loaded_session, from_read_model=True, event_id=loaded_phase.event_id
        )
        assert row["member_count"] == len(loaded_phase.seismogram_parameters)
        assert row["picked_member_count"] == row["member_count"] - 1


def _pick_marks(ax: object) -> list[float]:
    (marks,) = (
        c
        for c in ax.collections  # type: ignore[attr-defined]
        if isinstance(c, LineCollection) and c.get_label() == "initial picks"
    )
    return sorted(segment[0][0] for segment in marks.get_segments())


class TestPlotSeismograms:
    def test_event_plot_marks_each_initial_pick(self, loaded_session: Session) -> None:
        event = first(loaded_session, AimbatEvent)
        fig, ax = plot_seismograms(plot_for=event, return_fig=True)
        assert isinstance(fig, Figure)
        expected = sorted(
            mdates.date2num(pick.time) for s in event.seismograms for pick in s.picks
        )
        assert _pick_marks(ax) == pytest.approx(expected)

    def test_station_plot_marks_picks_from_the_origin(
        self, loaded_session: Session
    ) -> None:
        station = first(loaded_session, AimbatStation)
        fig, ax = plot_seismograms(plot_for=station, return_fig=True)
        assert isinstance(fig, Figure)
        expected = sorted(
            (pick.time - s.event.time).total_seconds()
            for s in station.seismograms
            for pick in s.picks
        )
        assert _pick_marks(ax) == pytest.approx(expected)

    def test_component_filter(self, loaded_session: Session) -> None:
        station = first(loaded_session, AimbatStation)
        component = station.seismograms[0].component
        _fig, ax = plot_seismograms(
            plot_for=station, return_fig=True, component=component
        )
        expected = [s for s in station.seismograms if s.component == component]
        assert len(ax.lines) == len(expected)

    def test_component_without_seismograms_is_named(
        self, loaded_session: Session
    ) -> None:
        station = first(loaded_session, AimbatStation)
        with pytest.raises(RuntimeError, match="on component X"):
            plot_seismograms(plot_for=station, return_fig=True, component="X")
