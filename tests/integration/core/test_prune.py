"""Integration tests for `aimbat.core.prune_project`."""

from pathlib import Path

import pytest
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import (
    PruneReport,
    add_phase,
    create_iccs_instance,
    prune_project,
    run_mccc,
    save_note,
)
from aimbat.core._iccs import current_instance_digest
from aimbat.core._snapshot import create_snapshot
from aimbat.core._validity import Validity
from aimbat.io import DataType, SourceUnavailableError
from aimbat.io._base import _source_probes
from aimbat.models import (
    AimbatDataSource,
    AimbatEvent,
    AimbatNote,
    AimbatPhase,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersSnapshot,
    AimbatSnapshot,
    AimbatStation,
)


def _first_event(session: Session) -> AimbatEvent:
    event = session.exec(select(AimbatEvent)).first()
    assert event is not None
    return event


def _phase(session: Session) -> AimbatPhase:
    """The phase P on Z of the first event."""
    return add_phase(session, _first_event(session).id, "P", "Z")


def _unlink_seismogram_source(session: Session, seismogram: AimbatSeismogram) -> Path:
    """Delete the file backing `seismogram` and return its path."""
    path = Path(seismogram.datasource.sourcename)
    path.unlink()
    return path


class TestPruneProject:
    def test_dry_run_reports_but_keeps_everything(
        self, loaded_session: Session
    ) -> None:
        event = _first_event(loaded_session)
        seismogram = event.seismograms[0]
        _unlink_seismogram_source(loaded_session, seismogram)

        report = prune_project(loaded_session, "all", dry_run=True)

        assert [s.id for s in report.orphan_seismograms] == [seismogram.id]
        assert not report.pruned
        assert loaded_session.get(AimbatSeismogram, seismogram.id) is not None

    def test_prune_deletes_seismogram_and_cascades(
        self, loaded_session: Session
    ) -> None:
        phase = _phase(loaded_session)
        member = phase.seismogram_parameters[0]
        seismogram = member.seismogram
        seismogram_id = seismogram.id
        datasource_id = seismogram.datasource.id
        parameters_id = member.id
        _unlink_seismogram_source(loaded_session, seismogram)

        report = prune_project(loaded_session, "all")

        assert report.pruned
        assert loaded_session.get(AimbatSeismogram, seismogram_id) is None
        assert loaded_session.get(AimbatDataSource, datasource_id) is None
        assert loaded_session.get(AimbatSeismogramParameters, parameters_id) is None
        assert len(phase.seismogram_parameters) > 0

    def test_report_graph_is_usable_after_prune(self, loaded_session: Session) -> None:
        """The returned report's relationships are not detached."""
        event = _first_event(loaded_session)
        seismogram = event.seismograms[0]
        station_name = seismogram.station.name
        _unlink_seismogram_source(loaded_session, seismogram)

        report = prune_project(loaded_session, "all")

        assert report.pruned
        assert report.orphan_seismograms[0].station.name == station_name
        assert report.orphan_seismograms[0].event.id == event.id

    def test_frozen_snapshot_rows_survive_prune(self, loaded_session: Session) -> None:
        phase = _phase(loaded_session)
        seismogram = phase.seismogram_parameters[0].seismogram
        seismogram_id = seismogram.id
        snapshot = create_snapshot(loaded_session, phase, comment="baseline")
        snapshot_id = snapshot.id
        count_before = snapshot.seismogram_count

        _unlink_seismogram_source(loaded_session, seismogram)
        prune_project(loaded_session, "all")

        assert loaded_session.exec(
            select(AimbatSeismogramParametersSnapshot)
            .where(AimbatSeismogramParametersSnapshot.snapshot_id == snapshot_id)
            .where(AimbatSeismogramParametersSnapshot.seismogram_id == seismogram_id)
        ).one()
        refreshed = loaded_session.get(AimbatSnapshot, snapshot_id)
        assert refreshed is not None
        assert refreshed.seismogram_count == count_before

    def test_live_quality_is_out_of_date_for_affected_phase(
        self, loaded_session: Session
    ) -> None:
        phase = _phase(loaded_session)
        phase_id = phase.id
        bound = create_iccs_instance(loaded_session, phase)
        run_mccc(loaded_session, phase, bound.iccs, all_seismograms=False)
        assert Validity.read(loaded_session, phase_id).mccc(phase_id)
        instance_before = current_instance_digest(loaded_session, phase_id)

        pruned, surviving = (m.seismogram for m in phase.seismogram_parameters[:2])
        surviving_id = surviving.id
        _unlink_seismogram_source(loaded_session, pruned)

        prune_project(loaded_session, "all")

        validity = Validity.read(loaded_session, phase_id)
        assert not validity.mccc(phase_id)
        assert not validity.iccs_cc(phase_id, surviving_id)
        assert current_instance_digest(loaded_session, phase_id) != instance_before

    def test_emptied_station_is_removed(self, loaded_session: Session) -> None:
        station = loaded_session.exec(select(AimbatStation)).first()
        assert station is not None
        station_id = station.id
        for seismogram in list(station.seismograms):
            path = Path(seismogram.datasource.sourcename)
            if path.exists():
                path.unlink()

        report = prune_project(loaded_session, "all", prune_empty_stations=True)

        assert station_id in {s.id for s in report.emptied_stations}
        assert loaded_session.get(AimbatStation, station_id) is None

    def test_emptied_event_kept_without_flag(self, loaded_session: Session) -> None:
        event = _first_event(loaded_session)
        event_id = event.id
        for seismogram in list(event.seismograms):
            _unlink_seismogram_source(loaded_session, seismogram)

        report = prune_project(loaded_session, event_id)

        assert event_id in {e.id for e in report.emptied_events}
        kept = loaded_session.get(AimbatEvent, event_id)
        assert kept is not None
        assert kept.seismograms == []

    def test_emptied_event_pruned_with_flag_reports_snapshot_loss(
        self, loaded_session: Session
    ) -> None:
        phase = _phase(loaded_session)
        event = phase.event
        event_id = event.id
        create_snapshot(loaded_session, phase, comment="baseline")
        for seismogram in list(event.seismograms):
            _unlink_seismogram_source(loaded_session, seismogram)

        report = prune_project(loaded_session, event_id, prune_empty_events=True)

        assert loaded_session.get(AimbatEvent, event_id) is None
        assert report.deleted_snapshots.get(event_id, 0) >= 1
        assert loaded_session.exec(select(AimbatSnapshot)).first() is None

    def test_declined_confirm_deletes_nothing(self, loaded_session: Session) -> None:
        seismogram = _first_event(loaded_session).seismograms[0]
        seismogram_id = seismogram.id
        _unlink_seismogram_source(loaded_session, seismogram)
        seen: list[PruneReport] = []

        def decline(report: PruneReport) -> bool:
            seen.append(report)
            return False

        report = prune_project(loaded_session, "all", confirm=decline)

        assert seen == [report]
        assert not report.pruned
        assert loaded_session.get(AimbatSeismogram, seismogram_id) is not None

    @pytest.mark.parametrize(
        ("prune_empty", "counted"),
        [
            (False, {"seismogram": 1}),
            (True, {"seismogram": 1, "station": 1, "event": 1}),
        ],
    )
    def test_cascaded_notes_are_counted(
        self, loaded_session: Session, prune_empty: bool, counted: dict[str, int]
    ) -> None:
        seismogram = _first_event(loaded_session).seismograms[0]
        save_note(loaded_session, "seismogram", seismogram.id, "seismogram")
        save_note(loaded_session, "station", seismogram.station_id, "station")
        save_note(loaded_session, "event", seismogram.event_id, "event")
        for each in loaded_session.exec(select(AimbatSeismogram)).all():
            _unlink_seismogram_source(loaded_session, each)

        report = prune_project(
            loaded_session,
            "all",
            prune_empty_stations=prune_empty,
            prune_empty_events=prune_empty,
        )

        assert report.cascaded_notes == counted
        remaining = len(loaded_session.exec(select(AimbatNote)).all())
        assert remaining == 3 - report.total_notes

    def test_unprobeable_datatype_warns_and_keeps_rows(
        self, loaded_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delitem(_source_probes, DataType.SAC)
        total = len(loaded_session.exec(select(AimbatSeismogram)).all())

        report = prune_project(loaded_session, "all")

        assert report.unprobeable.get(DataType.SAC) == total
        assert not report.orphan_seismograms
        assert len(loaded_session.exec(select(AimbatSeismogram)).all()) == total

    def test_source_unavailable_aborts_without_deleting(
        self, loaded_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(_context: object) -> bool:
            raise SourceUnavailableError("cannot stat")

        monkeypatch.setitem(_source_probes, DataType.SAC, _boom)
        event = _first_event(loaded_session)
        count_before = len(event.seismograms)

        with pytest.raises(SourceUnavailableError):
            prune_project(loaded_session, "all")

        loaded_session.refresh(event)
        assert len(event.seismograms) == count_before

    def test_missing_parent_directory_requires_force(
        self, loaded_session: Session, tmp_path: Path
    ) -> None:
        event = _first_event(loaded_session)
        seismogram = event.seismograms[0]
        # Point the source at a path whose parent does not exist.
        seismogram.datasource.sourcename = str(tmp_path / "gone" / "x.sac")
        loaded_session.add(seismogram.datasource)
        loaded_session.commit()

        with pytest.raises(SourceUnavailableError, match="parent directory"):
            prune_project(loaded_session, "all")

        report = prune_project(loaded_session, "all", force=True)
        assert report.pruned

    def test_unknown_event_id_raises(self, loaded_session: Session) -> None:
        from uuid import uuid4

        with pytest.raises(NoResultFound):
            prune_project(loaded_session, uuid4())
