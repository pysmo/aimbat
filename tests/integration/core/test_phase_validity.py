"""Validity of stored quality per phase, against parameters and initial picks."""

from uuid import UUID, uuid4

import pytest
from pandas import Timedelta
from phase_db import T0, db, make_event, make_pick, make_seismogram, session
from sqlmodel import Session

from aimbat.core import add_phase
from aimbat.core._validity import Validity, compute_digests, encode_members
from aimbat.models import (
    AimbatPhase,
    AimbatPhaseQuality,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersRead,
    AimbatSeismogramQuality,
)

__all__ = ["db", "session"]

type TwoMembers = tuple[AimbatPhase, UUID, UUID]


def _member(phase: AimbatPhase, seismogram_id: UUID) -> AimbatSeismogramParameters:
    return next(
        m for m in phase.seismogram_parameters if m.seismogram_id == seismogram_id
    )


def _stamp_iccs(session: Session, phase: AimbatPhase) -> None:
    """Store a CC value for every member, stamped as ICCS would stamp it."""
    digests = compute_digests(session, phase.id)[phase.id]
    for member in phase.seismogram_parameters:
        member.quality = AimbatSeismogramQuality.model_validate(
            {
                "seismogram_parameters_id": member.id,
                "iccs_cc": 0.9,
                "iccs_fingerprint": digests.seismogram_cc.get(member.seismogram_id),
            }
        )
    session.flush()


def _stamp_mccc(session: Session, phase: AimbatPhase, members: list[UUID]) -> None:
    """Store MCCC results for a run over `members`, stamped as MCCC would."""
    digests = compute_digests(session, phase.id)[phase.id]
    phase.quality = AimbatPhaseQuality.model_validate(
        {
            "phase_id": phase.id,
            "mccc_rmse": Timedelta(seconds=0.01),
            "mccc_members": encode_members(members),
            "mccc_fingerprint": digests.mccc(members),
        }
    )
    session.flush()


@pytest.fixture
def two_members(session: Session) -> TwoMembers:
    """A phase P on Z with two members, one picked and one not."""
    ev = make_event(session)
    picked = make_seismogram(session, ev, "AAA")
    unpicked = make_seismogram(session, ev, "BBB")
    make_pick(session, picked, "P")
    phase = add_phase(session, ev.id, "P", "Z")
    session.refresh(phase)
    return phase, picked.id, unpicked.id


class TestIccsValidity:
    def test_stamped_value_is_valid(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_iccs(session, phase)
        assert Validity.read(session, phase.id).iccs_cc(phase.id, picked)

    def test_member_without_initial_pick_is_never_valid(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, _, unpicked = two_members
        digests = compute_digests(session, phase.id)[phase.id]
        assert unpicked not in digests.seismogram_cc
        _stamp_iccs(session, phase)
        assert not Validity.read(session, phase.id).iccs_cc(phase.id, unpicked)

    def test_not_a_member_raises(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, _, _ = two_members
        with pytest.raises(KeyError):
            Validity.read(session, phase.id).iccs_cc(phase.id, uuid4())

    def test_phase_parameter_change_invalidates(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_iccs(session, phase)
        phase.parameters.window_post = phase.parameters.window_post + Timedelta(1, "s")
        session.flush()
        assert not Validity.read(session, phase.id).iccs_cc(phase.id, picked)

    def test_initial_pick_change_invalidates_without_refined_pick(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_iccs(session, phase)
        pick = _member(phase, picked).seismogram.picks[0]
        pick.time = pick.time + Timedelta(seconds=1)
        session.flush()
        assert not Validity.read(session, phase.id).iccs_cc(phase.id, picked)

    def test_initial_pick_change_keeps_validity_with_refined_pick(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _member(phase, picked).refined_pick = T0 + Timedelta(seconds=61)
        session.flush()
        _stamp_iccs(session, phase)
        pick = _member(phase, picked).seismogram.picks[0]
        pick.time = pick.time + Timedelta(seconds=1)
        session.flush()
        assert Validity.read(session, phase.id).iccs_cc(phase.id, picked)

    def test_new_initial_pick_changes_the_stack(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, unpicked = two_members
        _stamp_iccs(session, phase)
        make_pick(session, _member(phase, unpicked).seismogram, "P")
        assert not Validity.read(session, phase.id).iccs_cc(phase.id, picked)

    def test_phases_of_one_seismogram_are_independent(self, session: Session) -> None:
        ev = make_event(session)
        seismogram = make_seismogram(session, ev, "AAA")
        make_pick(session, seismogram, "P")
        make_pick(session, seismogram, "pP", seconds=100)
        p = add_phase(session, ev.id, "P", "Z")
        pp = add_phase(session, ev.id, "pP", "Z")
        session.refresh(p)
        session.refresh(pp)
        _stamp_iccs(session, p)
        _stamp_iccs(session, pp)
        pp.parameters.window_post = pp.parameters.window_post + Timedelta(1, "s")
        session.flush()
        validity = Validity.read(session)
        assert validity.iccs_cc(p.id, seismogram.id)
        assert not validity.iccs_cc(pp.id, seismogram.id)


class TestMcccValidity:
    def test_stamped_run_is_valid(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_mccc(session, phase, [picked])
        assert Validity.read(session, phase.id).mccc(phase.id)

    def test_mccc_parameter_change_invalidates(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_mccc(session, phase, [picked])
        phase.parameters.mccc_damp = phase.parameters.mccc_damp + 0.1
        session.flush()
        assert not Validity.read(session, phase.id).mccc(phase.id)

    def test_deleted_initial_pick_invalidates(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_mccc(session, phase, [picked])
        session.delete(_member(phase, picked).seismogram.picks[0])
        session.flush()
        assert not Validity.read(session, phase.id).mccc(phase.id)

    def test_stale_run_hides_mccc_refused(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, picked, _ = two_members
        _stamp_mccc(session, phase, [picked])
        member = _member(phase, picked)
        member.quality = AimbatSeismogramQuality.model_validate(
            {"seismogram_parameters_id": member.id, "mccc_refused": True}
        )
        session.flush()

        def read() -> bool | None:
            return AimbatSeismogramParametersRead.from_parameters(
                member, T0, Validity.read(session, phase.id)
            ).mccc_refused

        assert read() is True
        phase.parameters.mccc_damp = phase.parameters.mccc_damp + 0.1
        session.flush()
        assert read() is None

    def test_no_results_is_not_valid(
        self, session: Session, two_members: TwoMembers
    ) -> None:
        phase, _, _ = two_members
        assert not Validity.read(session, phase.id).mccc(phase.id)
