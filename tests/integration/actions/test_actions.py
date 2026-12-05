"""Integration tests for `aimbat.actions`.

Most rules of each operation are tested against `aimbat.core`. These tests
cover what the actions add (one transaction per call, lists of IDs, plain
results that outlive the session, the default engine, cache eviction).
"""

import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from pandas import Timedelta
from project_db import count, first
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, SQLModel, select

from aimbat import actions, core
from aimbat.core import _iccs as core_iccs
from aimbat.io import DataType
from aimbat.models import (
    AimbatEvent,
    AimbatNote,
    AimbatPhase,
    AimbatPhaseParametersSnapshot,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersSnapshot,
    AimbatSensor,
    AimbatSnapshot,
    AimbatStation,
)
from aimbat.types import PhaseParameter, SeismogramParameter

_UNKNOWN = uuid.UUID(int=0)

type _Model = (
    type[AimbatEvent] | type[AimbatStation] | type[AimbatSeismogram] | type[AimbatPhase]
)
type _Delete = Callable[[Sequence[uuid.UUID]], None]


def _ids(engine: Engine, model: _Model) -> list[uuid.UUID]:
    with Session(engine) as session:
        return list(session.exec(select(model.id)).all())


def _phase_id(engine: Engine, index: int = 0) -> uuid.UUID:
    """Add the phase P on Z to a loaded event."""
    return actions.add_phase(_ids(engine, AimbatEvent)[index], "P", "Z")


def _members(engine: Engine, phase_id: uuid.UUID) -> list[AimbatSeismogramParameters]:
    with Session(engine) as session:
        return list(
            session.exec(
                select(AimbatSeismogramParameters).where(
                    AimbatSeismogramParameters.phase_id == phase_id
                )
            ).all()
        )


class TestDefaultEngine:
    def test_uses_the_project_engine(self, loaded_engine: Engine) -> None:
        """Without `engine`, an action writes to `aimbat.db.engine`."""
        phase_id = _phase_id(loaded_engine)

        completed = actions.toggle_phase_completed(phase_id)

        with Session(loaded_engine) as session:
            phase = session.get_one(AimbatPhase, phase_id)
            assert phase.parameters.completed is completed


class TestListDeletes:
    @pytest.mark.parametrize(
        ("delete", "model"),
        [
            (actions.delete_events, AimbatEvent),
            (actions.delete_stations, AimbatStation),
            (actions.delete_sensors, AimbatSensor),
            (actions.delete_seismograms, AimbatSeismogram),
            (actions.delete_phases, AimbatPhase),
        ],
    )
    def test_deletes_every_id(
        self, loaded_engine: Engine, delete: _Delete, model: _Model
    ) -> None:
        _phase_id(loaded_engine, 0)
        _phase_id(loaded_engine, 1)
        ids = _ids(loaded_engine, model)[:2]
        before = count(loaded_engine, model)

        delete(ids)

        assert count(loaded_engine, model) == before - 2

    @pytest.mark.parametrize(
        ("delete", "model", "label"),
        [
            (actions.delete_events, AimbatEvent, "event"),
            (actions.delete_stations, AimbatStation, "station"),
            (actions.delete_sensors, AimbatSensor, "sensor"),
            (actions.delete_seismograms, AimbatSeismogram, "seismogram"),
            (actions.delete_phases, AimbatPhase, "phase"),
        ],
    )
    def test_unknown_id_deletes_nothing(
        self, loaded_engine: Engine, delete: _Delete, model: _Model, label: str
    ) -> None:
        _phase_id(loaded_engine)
        known = _ids(loaded_engine, model)[0]
        before = count(loaded_engine, model)

        with pytest.raises(NoResultFound, match=f"No {label} found with ID {_UNKNOWN}"):
            delete([known, _UNKNOWN])

        assert count(loaded_engine, model) == before

    def test_failure_part_way_deletes_nothing(
        self, loaded_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An action is one transaction: a failure undoes what it already did."""
        ids = _ids(loaded_engine, AimbatEvent)[:2]
        real_delete = core.delete_event
        calls = 0

        def _fail_second(session: Session, event_id: uuid.UUID) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("simulated failure")
            real_delete(session, event_id)

        monkeypatch.setattr(core, "delete_event", _fail_second)
        before = count(loaded_engine, AimbatEvent)

        with pytest.raises(RuntimeError):
            actions.delete_events(ids)

        assert calls == 2
        assert count(loaded_engine, AimbatEvent) == before

    @pytest.mark.parametrize("what", ["event", "phase"])
    def test_delete_evicts_cached_iccs(self, loaded_engine: Engine, what: str) -> None:
        phase_id = _phase_id(loaded_engine)
        actions.prepare_iccs(phase_id)
        assert core_iccs._cached_iccs(phase_id) is not None

        if what == "event":
            actions.delete_events([_ids(loaded_engine, AimbatEvent)[0]])
        else:
            actions.delete_phases([phase_id])

        assert core_iccs._cached_iccs(phase_id) is None

    @pytest.mark.parametrize("what", ["seismogram", "sensor", "station"])
    def test_deleting_a_member_rebuilds_cached_iccs(
        self, loaded_engine: Engine, what: str
    ) -> None:
        """The phase survives, so its next instance no longer has the member."""
        phase_id = _phase_id(loaded_engine)
        before = actions.prepare_iccs(phase_id)
        with Session(loaded_engine) as session:
            member = session.exec(
                select(AimbatSeismogramParameters).where(
                    AimbatSeismogramParameters.phase_id == phase_id
                )
            ).first()
            assert member is not None
            seismogram_id = member.seismogram_id
            sensor_id = member.seismogram.sensor_id
            station_id = member.seismogram.station.id

        if what == "seismogram":
            actions.delete_seismograms([seismogram_id])
        elif what == "sensor":
            actions.delete_sensors([sensor_id])
        else:
            actions.delete_stations([station_id])

        after = actions.prepare_iccs(phase_id)
        assert after is not before
        assert seismogram_id not in {s.extra["id"] for s in after.iccs.seismograms}

    def test_duplicates_and_empty_list(self, loaded_engine: Engine) -> None:
        seismogram_id = _ids(loaded_engine, AimbatSeismogram)[0]
        before = count(loaded_engine, AimbatSeismogram)

        actions.delete_seismograms([])
        actions.delete_seismograms([seismogram_id, seismogram_id])

        assert count(loaded_engine, AimbatSeismogram) == before - 1

    def test_delete_snapshots(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        actions.create_snapshot(phase_id, "one")
        ids = _ids(loaded_engine, AimbatSnapshot)  # type: ignore[arg-type]
        assert len(ids) == 2

        with pytest.raises(NoResultFound, match="No snapshot found"):
            actions.delete_snapshots([*ids, _UNKNOWN])
        assert count(loaded_engine, AimbatSnapshot) == 2

        actions.delete_snapshots(ids)
        assert count(loaded_engine, AimbatSnapshot) == 0

    def test_delete_snapshot_removes_only_its_copies(
        self, loaded_engine: Engine
    ) -> None:
        phase_id = _phase_id(loaded_engine)
        keep = actions.create_snapshot(phase_id, "keep")
        drop = actions.create_snapshot(phase_id, "drop")
        members = len(_members(loaded_engine, phase_id))

        actions.delete_snapshots([drop])

        with Session(loaded_engine) as session:
            kept = session.get_one(AimbatSnapshot, keep)
            assert kept.phase_parameters_snapshot is not None
            assert len(kept.seismogram_parameters_snapshots) == members
        assert count(loaded_engine, AimbatPhaseParametersSnapshot) == 2
        assert count(loaded_engine, AimbatSeismogramParametersSnapshot) == 2 * members


class TestSeismogramParameters:
    def test_set_on_several(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        all_ids = [m.seismogram_id for m in _members(loaded_engine, phase_id)]
        ids = all_ids[:3]

        actions.set_seismogram_parameters(
            phase_id, ids, {SeismogramParameter.FLIP: True}
        )

        flips = {m.seismogram_id: m.flip for m in _members(loaded_engine, phase_id)}
        assert flips == {sid: sid in ids for sid in all_ids}

    def test_reset_several(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        ids = [m.seismogram_id for m in _members(loaded_engine, phase_id)][:2]
        actions.set_seismogram_parameters(
            phase_id, ids, {SeismogramParameter.FLIP: True}
        )

        actions.reset_seismogram_parameters(phase_id, ids)

        assert not any(m.flip for m in _members(loaded_engine, phase_id))

    def test_reset_unknown_id_changes_nothing(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        seismogram_id = _members(loaded_engine, phase_id)[0].seismogram_id
        actions.set_seismogram_parameters(
            phase_id, [seismogram_id], {SeismogramParameter.FLIP: True}
        )

        with pytest.raises(NoResultFound):
            actions.reset_seismogram_parameters(phase_id, [seismogram_id, _UNKNOWN])

        flips = {m.seismogram_id: m.flip for m in _members(loaded_engine, phase_id)}
        assert flips[seismogram_id] is True


class TestPhaseParameters:
    def test_invalid_value_changes_nothing(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        with Session(loaded_engine) as session:
            before = session.get_one(AimbatPhase, phase_id).parameters.min_cc

        with pytest.raises(ValidationError):
            actions.set_phase_parameters(phase_id, {PhaseParameter.MIN_CC: 2.0})

        with Session(loaded_engine) as session:
            assert session.get_one(AimbatPhase, phase_id).parameters.min_cc == before

    def test_rejected_write_evicts_cached_iccs(self, loaded_engine: Engine) -> None:
        """A refused value an interactive tool applied does not stay cached.

        `min_cc` is unbounded on the pysmo instance but limited to [0, 1] in
        the database, so a tool can leave a value on the cached instance that
        storing then refuses.
        """
        phase_id = _phase_id(loaded_engine)
        bound = actions.prepare_iccs(phase_id)
        assert core_iccs._cached_iccs(phase_id) is bound
        bound.iccs.min_cc = 1.5

        with pytest.raises(ValidationError):
            actions.set_phase_parameters(phase_id, {PhaseParameter.MIN_CC: 1.5})

        assert core_iccs._cached_iccs(phase_id) is None


class TestPicks:
    def test_sets_each_refined_pick(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        with Session(loaded_engine) as session:
            initial = core.initial_picks(
                session, session.get_one(AimbatPhase, phase_id)
            )
        picks = {
            sid: time + Timedelta(seconds=i)
            for i, (sid, time) in enumerate(initial.items())
        }

        actions.set_picks(phase_id, picks)

        refined = {
            m.seismogram_id: m.refined_pick for m in _members(loaded_engine, phase_id)
        }
        assert refined == picks

    def test_seismogram_of_another_phase_changes_nothing(
        self, loaded_engine: Engine
    ) -> None:
        own = _phase_id(loaded_engine, 0)
        other = _phase_id(loaded_engine, 1)
        own_id = _members(loaded_engine, own)[0].seismogram_id
        other_id = _members(loaded_engine, other)[0].seismogram_id
        with Session(loaded_engine) as session:
            time = core.initial_picks(session, session.get_one(AimbatPhase, own))[
                own_id
            ]

        with pytest.raises(NoResultFound, match=str(other_id)):
            actions.set_picks(own, {own_id: time, other_id: time})

        assert all(m.refined_pick is None for m in _members(loaded_engine, own))


class TestIccs:
    def test_prepare_keeps_the_cc_values(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        actions.prepare_iccs(phase_id)

        with Session(loaded_engine) as session:
            members = session.get_one(AimbatPhase, phase_id).seismogram_parameters
            assert all(
                m.quality is not None and m.quality.iccs_cc is not None for m in members
            )

    @pytest.mark.parametrize("run", ["run_iccs", "run_mccc"])
    def test_failed_run_evicts_cached_iccs(
        self, loaded_engine: Engine, monkeypatch: pytest.MonkeyPatch, run: str
    ) -> None:
        """A run that fails part way does not leave its changes cached."""
        phase_id = _phase_id(loaded_engine)
        actions.prepare_iccs(phase_id)
        assert core_iccs._cached_iccs(phase_id) is not None

        def fail(*args: object) -> None:
            raise RuntimeError("part way")

        monkeypatch.setattr(core, run, fail)
        with pytest.raises(RuntimeError, match="part way"):
            getattr(actions, run)(phase_id)

        assert core_iccs._cached_iccs(phase_id) is None

    def test_interrupted_change_evicts_cached_iccs(self, loaded_engine: Engine) -> None:
        """A tool cancelled after changing the instance does not leave it cached."""
        phase_id = _phase_id(loaded_engine)
        bound = actions.prepare_iccs(phase_id)

        def change_then_cancel() -> None:
            bound.iccs.min_cc = 0.9
            raise KeyboardInterrupt

        with (
            pytest.raises(KeyboardInterrupt),
            actions.discard_cached_iccs_on_failure(phase_id),
        ):
            change_then_cancel()

        assert core_iccs._cached_iccs(phase_id) is None

    def test_failed_rewrite_on_a_cache_hit_evicts_it(
        self, loaded_engine: Engine
    ) -> None:
        """An instance changed in place so that no CC value can be computed is dropped."""
        phase_id = _phase_id(loaded_engine)
        bound = actions.prepare_iccs(phase_id)
        ids = [s.extra["id"] for s in bound.iccs.seismograms]
        actions.set_seismogram_parameters(
            phase_id, ids, {SeismogramParameter.SELECT: False}
        )
        for seismogram in bound.iccs.seismograms:
            seismogram.select = False
        bound.iccs.clear_cache()
        with Session(loaded_engine) as session:
            bound.mark_current(session)

        with pytest.raises(ValueError, match="no seismograms are selected"):
            actions.prepare_iccs(phase_id)

        assert core_iccs._cached_iccs(phase_id) is None

    def test_run_iccs_commits_the_refined_picks(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        assert all(m.refined_pick is None for m in _members(loaded_engine, phase_id))

        run = actions.run_iccs(phase_id)

        assert all(
            m.refined_pick is not None for m in _members(loaded_engine, phase_id)
        )
        assert run.summary.message


class TestAddData:
    def test_result_outlives_the_session(
        self, patched_engine: Engine, multi_event_data: Sequence[Path]
    ) -> None:
        result = actions.add_data(multi_event_data, DataType.SAC)

        assert len(result.sources) == len(multi_event_data)
        assert all(s.new_seismogram for s in result.sources)
        assert len(result.pick_changes) == len(multi_event_data)
        assert count(patched_engine, AimbatSeismogram) == len(multi_event_data)
        assert count(patched_engine, AimbatSnapshot) == 0

    def test_dry_run_changes_nothing(
        self, patched_engine: Engine, multi_event_data: Sequence[Path]
    ) -> None:
        result = actions.add_data(multi_event_data, DataType.SAC, dry_run=True)

        assert result.dry_run
        assert len(result.sources) == len(multi_event_data)
        assert all(s.new_station for s in result.sources[:1])
        assert count(patched_engine, AimbatSeismogram) == 0

    def test_dry_run_predicts_the_new_records(
        self, patched_engine: Engine, multi_event_data: Sequence[Path]
    ) -> None:
        """Data sources of one event share its ID in a dry run, as in a real add."""
        dry = actions.add_data(multi_event_data, DataType.SAC, dry_run=True)
        actions.add_data(multi_event_data, DataType.SAC)

        predicted: dict[type[SQLModel], set[uuid.UUID]] = {
            AimbatStation: {s.station_id for s in dry.sources if s.new_station},
            AimbatSensor: {s.sensor_id for s in dry.sources if s.new_sensor},
            AimbatEvent: {s.event_id for s in dry.sources if s.new_event},
            AimbatSeismogram: {s.seismogram_id for s in dry.sources},
        }
        for model, ids in predicted.items():
            assert len(ids) == count(patched_engine, model), model
        assert count(patched_engine, AimbatEvent) < len(multi_event_data)

    def test_readding_reports_nothing_new(
        self, loaded_engine: Engine, multi_event_data: Sequence[Path]
    ) -> None:
        result = actions.add_data(multi_event_data, DataType.SAC)

        assert not any(s.new_seismogram for s in result.sources)
        assert not result.pick_changes


class TestPruneData:
    @staticmethod
    def _remove_one_source(engine: Engine) -> uuid.UUID:
        with Session(engine) as session:
            seismogram = first(session, AimbatSeismogram)
            Path(seismogram.datasource.sourcename).unlink()
            return seismogram.id

    def test_dry_run_result_outlives_the_session(self, loaded_engine: Engine) -> None:
        seismogram_id = self._remove_one_source(loaded_engine)

        result = actions.prune_data("all", dry_run=True)

        assert [o.seismogram_id for o in result.orphans] == [seismogram_id]
        assert result.orphans[0].channel.count(".") == 3
        assert not result.pruned
        with Session(loaded_engine) as session:
            assert session.get(AimbatSeismogram, seismogram_id) is not None

    def test_confirm_sees_plain_result(self, loaded_engine: Engine) -> None:
        seismogram_id = self._remove_one_source(loaded_engine)
        seen: list[actions.PruneResult] = []

        def confirm(result: actions.PruneResult) -> bool:
            seen.append(result)
            return True

        result = actions.prune_data("all", confirm=confirm)

        assert [o.seismogram_id for o in seen[0].orphans] == [seismogram_id]
        assert result.pruned
        assert result.orphans[0].event_time is not None
        with Session(loaded_engine) as session:
            assert session.get(AimbatSeismogram, seismogram_id) is None

    def test_scoped_to_one_event(self, loaded_engine: Engine) -> None:
        with Session(loaded_engine) as session:
            events = session.exec(select(AimbatEvent)).all()
            kept, pruned = events[0].seismograms[0], events[1].seismograms[0]
            Path(kept.datasource.sourcename).unlink()
            Path(pruned.datasource.sourcename).unlink()
            kept_id, pruned_id, event_id = kept.id, pruned.id, events[1].id

        actions.prune_data(event_id, confirm=lambda _: True)

        with Session(loaded_engine) as session:
            assert session.get(AimbatSeismogram, kept_id) is not None
            assert session.get(AimbatSeismogram, pruned_id) is None


class TestNotesAndSnapshots:
    def test_save_note(self, loaded_engine: Engine) -> None:
        event_id = _ids(loaded_engine, AimbatEvent)[0]

        raced = actions.save_note("event", event_id, "hello", expected_previous="")

        assert raced is False
        with Session(loaded_engine) as session:
            note = session.exec(
                select(AimbatNote).where(AimbatNote.event_id == event_id)
            ).one()
            assert note.content == "hello"

    def test_create_and_roll_back(self, loaded_engine: Engine) -> None:
        phase_id = _phase_id(loaded_engine)
        seismogram_id = _members(loaded_engine, phase_id)[0].seismogram_id

        snapshot_id = actions.create_snapshot(phase_id, "before")
        actions.set_seismogram_parameters(
            phase_id, [seismogram_id], {SeismogramParameter.FLIP: True}
        )
        actions.rollback_to_snapshot(snapshot_id)

        flips = {m.seismogram_id: m.flip for m in _members(loaded_engine, phase_id)}
        assert flips[seismogram_id] is False
        assert count(loaded_engine, AimbatSnapshot) == 2
