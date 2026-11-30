"""Snapshots of a phase: deleting, listing, the snapshot tables and results.

What a snapshot freezes and what a rollback restores is in
`test_phase_snapshots.py`.
"""

import uuid

import pytest
from pandas import Timedelta
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import (
    add_phase,
    create_iccs_instance,
    delete_seismogram,
    run_mccc,
)
from aimbat.core._snapshot import (
    create_snapshot,
    delete_snapshot,
    dump_phase_parameter_snapshot_table,
    dump_phase_quality_snapshot_table,
    dump_seismogram_parameter_snapshot_table,
    dump_seismogram_quality_snapshot_table,
    dump_snapshot_quality_table,
    dump_snapshot_results,
    dump_snapshot_table,
    get_snapshot_quality,
    get_snapshots,
    rollback_to_snapshot,
)
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatSeismogramParametersSnapshot,
    AimbatSnapshot,
)


@pytest.fixture
def after_mccc(loaded_session: Session, loaded_phase: AimbatPhase) -> AimbatSnapshot:
    """A snapshot taken after an MCCC run on the phase."""
    bound = create_iccs_instance(loaded_session, loaded_phase)
    run_mccc(loaded_session, loaded_phase, bound.iccs, all_seismograms=False)
    return create_snapshot(loaded_session, loaded_phase, comment="after MCCC")


class TestDeleteAndRollback:
    def test_delete(self, loaded_session: Session, loaded_phase: AimbatPhase) -> None:
        snapshot = create_snapshot(loaded_session, loaded_phase)
        delete_snapshot(loaded_session, snapshot.id)
        assert loaded_session.get(AimbatSnapshot, snapshot.id) is None
        assert len(get_snapshots(loaded_session, loaded_phase.id)) == 1

    @pytest.mark.parametrize("call", [delete_snapshot, rollback_to_snapshot])
    def test_unknown_snapshot_raises(
        self, loaded_session: Session, call: object
    ) -> None:
        with pytest.raises(NoResultFound):
            call(loaded_session, uuid.uuid4())  # type: ignore[operator]

    def test_rollback_after_a_seismogram_was_deleted(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        """A frozen member whose seismogram is gone is kept and skipped."""
        snapshot = create_snapshot(loaded_session, loaded_phase)
        deleted = loaded_phase.seismogram_parameters[0].seismogram_id
        delete_seismogram(loaded_session, deleted)

        rollback_to_snapshot(loaded_session, snapshot.id)

        assert loaded_session.exec(
            select(AimbatSeismogramParametersSnapshot)
            .where(AimbatSeismogramParametersSnapshot.snapshot_id == snapshot.id)
            .where(AimbatSeismogramParametersSnapshot.seismogram_id == deleted)
        ).one()


class TestGetSnapshots:
    def test_by_phase_in_sequence(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        create_snapshot(loaded_session, loaded_phase)
        other = add_phase(loaded_session, loaded_phase.event_id, "pP", "Z")
        assert [s.sequence for s in get_snapshots(loaded_session, loaded_phase.id)] == [
            1,
            2,
        ]
        assert len(get_snapshots(loaded_session, other.id)) == 1
        assert len(get_snapshots(loaded_session)) == 3


class TestTables:
    def test_snapshot_table(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        (row,) = dump_snapshot_table(
            loaded_session, loaded_phase.id, from_read_model=True
        )
        assert row["automatic"] is True
        assert row["seismogram_count"] == len(loaded_phase.seismogram_parameters)
        (aliased,) = dump_snapshot_table(
            loaded_session, loaded_phase.id, from_read_model=True, by_alias=True
        )
        assert "seismogramCount" in aliased

    def test_frozen_parameter_tables(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        (parameters,) = dump_phase_parameter_snapshot_table(
            loaded_session, loaded_phase.id
        )
        assert parameters["min_cc"] == loaded_phase.parameters.min_cc
        members = dump_seismogram_parameter_snapshot_table(
            loaded_session, loaded_phase.id
        )
        assert len(members) == len(loaded_phase.seismogram_parameters)
        excluded = dump_seismogram_parameter_snapshot_table(
            loaded_session, loaded_phase.id, exclude={"flip"}
        )
        assert "flip" not in excluded[0]

    def test_frozen_quality_tables(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        after_mccc: AimbatSnapshot,
    ) -> None:
        phase_rows = dump_phase_quality_snapshot_table(loaded_session, loaded_phase.id)
        frozen = {row["snapshot_id"]: row for row in phase_rows}
        assert frozen[str(after_mccc.id)]["mccc_rmse"] is not None
        member_rows = [
            row
            for row in dump_seismogram_quality_snapshot_table(
                loaded_session, loaded_phase.id
            )
            if row["snapshot_id"] == str(after_mccc.id)
        ]
        assert len(member_rows) == len(loaded_phase.seismogram_parameters)
        assert all(row["iccs_cc"] is not None for row in member_rows)

    def test_snapshot_quality(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        after_mccc: AimbatSnapshot,
    ) -> None:
        stats = get_snapshot_quality(loaded_session, after_mccc.id)
        assert stats.snapshot_id == after_mccc.id
        assert stats.mccc_rmse is not None

    def test_snapshot_quality_unknown_snapshot_raises(
        self, loaded_session: Session
    ) -> None:
        with pytest.raises(NoResultFound):
            get_snapshot_quality(loaded_session, uuid.uuid4())

    def test_snapshot_quality_table(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        after_mccc: AimbatSnapshot,
    ) -> None:
        other_event_id = loaded_session.exec(
            select(AimbatEvent.id).where(AimbatEvent.id != loaded_phase.event_id)
        ).first()
        assert other_event_id is not None
        other = add_phase(loaded_session, other_event_id, "P", "Z")

        rows = dump_snapshot_quality_table(loaded_session, phase_id=loaded_phase.id)

        by_id = {row["snapshot_id"]: row for row in rows}
        assert set(by_id) == {
            str(s.id) for s in get_snapshots(loaded_session, loaded_phase.id)
        }
        assert by_id[str(after_mccc.id)]["mccc_rmse"] is not None
        assert all("station_id" not in row for row in rows)
        everything = dump_snapshot_quality_table(loaded_session)
        assert {row["phase_id"] for row in everything} == {
            str(loaded_phase.id),
            str(other.id),
        }


class TestSnapshotResults:
    def test_envelope_and_one_row_per_member(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        after_mccc: AimbatSnapshot,
    ) -> None:
        results = dump_snapshot_results(loaded_session, after_mccc.id)
        assert results["snapshot_id"] == str(after_mccc.id)
        assert results["snapshot_comment"] == "after MCCC"
        assert results["event_id"] == str(loaded_phase.event_id)
        assert (results["phase_name"], results["phase_component"]) == ("P", "Z")
        assert results["mccc_rmse"] is not None
        rows = results["seismograms"]
        assert len(rows) == len(loaded_phase.seismogram_parameters)
        assert all("snapshot_id" not in row and "mccc_rmse" not in row for row in rows)
        assert all(row["refined_pick"] is not None for row in rows)

    def test_without_mccc(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        (automatic,) = loaded_phase.snapshots
        results = dump_snapshot_results(loaded_session, automatic.id)
        assert results["mccc_rmse"] is None
        assert all(row["mccc_error"] is None for row in results["seismograms"])

    def test_by_alias(
        self, loaded_session: Session, after_mccc: AimbatSnapshot
    ) -> None:
        results = dump_snapshot_results(loaded_session, after_mccc.id, by_alias=True)
        assert "snapshotId" in results
        assert "refinedPick" in results["seismograms"][0]

    def test_unknown_snapshot_raises(self, loaded_session: Session) -> None:
        with pytest.raises(NoResultFound):
            dump_snapshot_results(loaded_session, uuid.uuid4())


def test_rollback_restores_mccc_time_shift(
    loaded_session: Session, loaded_phase: AimbatPhase, after_mccc: AimbatSnapshot
) -> None:
    """Refined picks set by MCCC come back after they are moved."""
    member = loaded_phase.seismogram_parameters[0]
    refined = member.refined_pick
    assert refined is not None
    member.refined_pick = refined + Timedelta(seconds=1)
    loaded_session.flush()
    rollback_to_snapshot(loaded_session, after_mccc.id)
    assert member.refined_pick == refined
