"""Quality statistics of a phase, from live quality and from a snapshot."""

import pandas as pd
import pytest
from phase_db import db, make_event, make_pick, make_seismogram, session
from sqlmodel import Session

from aimbat.core import add_phase
from aimbat.core._snapshot import create_snapshot
from aimbat.core._validity import Validity, compute_digests, encode_members
from aimbat.models import (
    AimbatPhase,
    AimbatPhaseQuality,
    AimbatSeismogramQuality,
    SeismogramQualityStats,
)

__all__ = ["db", "session"]

_MEMBERS = 4


@pytest.fixture
def phase(session: Session) -> AimbatPhase:
    """A phase P on Z with four members, all picked, and no quality."""
    ev = make_event(session)
    for name in ("AAA", "BBB", "CCC", "DDD"):
        make_pick(session, make_seismogram(session, ev, name), "P")
    phase = add_phase(session, ev.id, "P", "Z")
    session.refresh(phase)
    return phase


def _write_quality(
    session: Session, phase: AimbatPhase, count: int, *, with_mccc: bool
) -> None:
    """Stamp quality on the first `count` members as ICCS and MCCC would."""
    digests = compute_digests(session, phase.id)[phase.id]
    members = phase.seismogram_parameters[:count]
    for member in members:
        if member.quality is None:
            member.quality = AimbatSeismogramQuality.model_validate(
                {"seismogram_parameters_id": member.id}
            )
        quality = member.quality
        quality.iccs_cc = 0.8
        quality.iccs_fingerprint = digests.seismogram_cc[member.seismogram_id]
        quality.mccc_cc_mean = 0.9 if with_mccc else None
        quality.mccc_cc_std = 0.05 if with_mccc else None
        quality.mccc_error = pd.Timedelta(microseconds=100) if with_mccc else None
    if with_mccc:
        in_run = [m.seismogram_id for m in members]
        if phase.quality is None:
            phase.quality = AimbatPhaseQuality.model_validate({"phase_id": phase.id})
        phase.quality.mccc_rmse = pd.Timedelta(milliseconds=1)
        phase.quality.mccc_members = encode_members(in_run)
        phase.quality.mccc_fingerprint = digests.mccc(in_run)
    session.flush()


def _stats(session: Session, phase: AimbatPhase) -> SeismogramQualityStats:
    return SeismogramQualityStats.from_phase(phase, Validity.read(session, phase.id))


class TestFromPhase:
    def test_all_none_without_quality(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        stats = _stats(session, phase)
        assert stats.count == _MEMBERS
        assert stats.cc_mean is None
        assert stats.mccc_cc_mean is None
        assert stats.mccc_rmse is None

    def test_aggregates_iccs_cc(self, session: Session, phase: AimbatPhase) -> None:
        _write_quality(session, phase, _MEMBERS, with_mccc=False)
        stats = _stats(session, phase)
        assert stats.cc_mean == pytest.approx(0.8)
        assert stats.mccc_cc_mean is None

    def test_aggregates_mccc(self, session: Session, phase: AimbatPhase) -> None:
        _write_quality(session, phase, _MEMBERS, with_mccc=True)
        stats = _stats(session, phase)
        assert stats.mccc_cc_mean == pytest.approx(0.9)
        assert stats.mccc_cc_std == pytest.approx(0.05)
        assert stats.mccc_rmse == pd.Timedelta(milliseconds=1)

    def test_count_is_every_member(self, session: Session, phase: AimbatPhase) -> None:
        _write_quality(session, phase, 2, with_mccc=False)
        assert _stats(session, phase).count == _MEMBERS

    def test_stale_values_are_left_out(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _write_quality(session, phase, _MEMBERS, with_mccc=True)
        phase.parameters.corners += 1
        session.flush()
        stats = _stats(session, phase)
        assert stats.cc_mean is None
        assert stats.mccc_cc_mean is None
        assert stats.mccc_rmse is None


class TestFromSnapshot:
    def test_all_none_without_quality(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        stats = SeismogramQualityStats.from_snapshot(create_snapshot(session, phase))
        assert stats.count == _MEMBERS
        assert stats.cc_mean is None
        assert stats.mccc_rmse is None

    def test_aggregates_frozen_quality(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _write_quality(session, phase, _MEMBERS, with_mccc=True)
        stats = SeismogramQualityStats.from_snapshot(create_snapshot(session, phase))
        assert stats.cc_mean == pytest.approx(0.8)
        assert stats.mccc_cc_mean == pytest.approx(0.9)
        assert stats.mccc_rmse == pd.Timedelta(milliseconds=1)

    def test_is_independent_of_live_changes(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _write_quality(session, phase, _MEMBERS, with_mccc=True)
        snapshot = create_snapshot(session, phase)
        _write_quality(session, phase, _MEMBERS, with_mccc=False)
        stats = SeismogramQualityStats.from_snapshot(snapshot)
        assert stats.mccc_cc_mean == pytest.approx(0.9)
