"""Importing data sources through `aimbat.actions.add_data`: picks and refusals."""

import json
import re
import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from loguru import logger
from pandas import Timedelta, Timestamp
from project_db import count, first
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlmodel import Session, select
from testkit.fixtures import (
    ICCS_EVENTS_DIR,
    MULTI_PHASE_EVENTS_DIR,
    THREE_COMPONENT_EVENTS_DIR,
)

from pysmo.classes import SAC

from aimbat import actions, settings
from aimbat.core import _data
from aimbat.core._validity import Validity
from aimbat.io import DataType
from aimbat.models import (
    AimbatDataSource,
    AimbatEvent,
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSnapshot,
    AimbatStation,
)

FIJI = MULTI_PHASE_EVENTS_DIR / "fiji_region"
THREE_COMPONENT_FIJI = THREE_COMPONENT_EVENTS_DIR / "fiji_region"


def _copy(paths: Iterable[Path], directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    return [Path(shutil.copy(p, directory / p.name)) for p in paths]


def _edit(path: Path, **headers: Any) -> None:
    """Set SAC headers of a file, a `t` or `a` header as an offset from `b`."""
    sac = SAC.from_file(path)
    for name, value in headers.items():
        if isinstance(value, Timedelta):
            setattr(sac.timestamps, name, sac.timestamps.b + value)
        else:
            setattr(sac.native, name, value)
    sac.write(path)


def _picks(engine: Engine) -> dict[tuple[UUID, str], Any]:
    with Session(engine) as session:
        return {
            (p.seismogram_id, p.phase_name): p.time
            for p in session.exec(select(AimbatPick)).all()
        }


@pytest.fixture
def fiji(tmp_path: Path) -> list[Path]:
    """Four seismograms of one event, with labelled P and pP picks."""
    return _copy(sorted(FIJI.glob("*.BHZ"))[:4], tmp_path / "fiji")


class TestPicks:
    def test_named_picks_are_stored(self, engine: Engine, fiji: list[Path]) -> None:
        result = actions.add_data(fiji, DataType.SAC, engine=engine)
        names = {name for _, name in _picks(engine)}
        assert names == {"P", "pP"}
        assert len(result.pick_changes) == len(_picks(engine))
        assert all(c.previous is None for c in result.pick_changes)

    def test_re_add_writes_changed_times_and_deletes_nothing(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        actions.add_data(fiji, DataType.SAC, engine=engine)
        before = _picks(engine)
        _edit(fiji[0], t0=Timedelta(seconds=100), t5=None, kt5=None)
        result = actions.add_data(fiji, DataType.SAC, engine=engine)
        after = _picks(engine)
        assert after.keys() == before.keys()
        (change,) = result.pick_changes
        assert change.phase_name == "P"
        assert after[(change.seismogram_id, "P")] == change.time
        assert before[(change.seismogram_id, "P")] == change.previous

    def test_unchanged_re_add_changes_nothing(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        actions.add_data(fiji, DataType.SAC, engine=engine)
        assert not actions.add_data(fiji, DataType.SAC, engine=engine).pick_changes

    def test_dry_run_lists_changes_and_stores_nothing(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        result = actions.add_data(fiji, DataType.SAC, dry_run=True, engine=engine)
        assert result.pick_changes
        assert not _picks(engine)
        assert count(engine, AimbatSeismogram) == 0

    def test_phases_selects_the_picks_to_store(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        _edit(fiji[0], kt0=None)
        actions.add_data(fiji, DataType.SAC, phases=["pP"], engine=engine)
        assert {name for _, name in _picks(engine)} == {"pP"}
        assert count(engine, AimbatSeismogram) == len(fiji)

    def test_unnamed_pick_is_refused(self, engine: Engine, fiji: list[Path]) -> None:
        _edit(fiji[1], kt0=None)
        with pytest.raises(ValueError, match="without a phase name in t0"):
            actions.add_data(fiji, DataType.SAC, engine=engine)
        assert count(engine, AimbatSeismogram) == 0

    def test_unlabelled_a_is_p(self, engine: Engine, fiji: list[Path]) -> None:
        (path,) = fiji[:1]
        _edit(path, t0=None, kt0=None, a=Timedelta(seconds=110), ka=None)
        actions.add_data([path], DataType.SAC, engine=engine)
        assert {name for _, name in _picks(engine)} == {"P", "pP"}

    def test_two_times_for_one_phase_are_refused(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        _edit(fiji[0], a=Timedelta(seconds=1), ka=None)
        with pytest.raises(ValueError, match="two times for phase P"):
            actions.add_data(fiji, DataType.SAC, engine=engine)
        assert not _picks(engine)

    def test_pick_after_the_end_is_refused(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        sac = SAC.from_file(fiji[0])
        after_end = sac.timestamps.e - sac.timestamps.b + Timedelta(seconds=1)
        _edit(fiji[0], t5=after_end)
        with pytest.raises(ValueError, match="after the end of its seismogram"):
            actions.add_data(fiji, DataType.SAC, engine=engine)
        assert not _picks(engine)


class TestPhases:
    def test_new_seismogram_joins_existing_phases_without_a_snapshot(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        actions.add_data(fiji[:3], DataType.SAC, engine=engine)
        with Session(engine) as session:
            event_id = session.exec(select(AimbatEvent.id)).one()
        phase_id = actions.add_phase(event_id, "P", "Z", engine=engine)
        actions.add_data(fiji, DataType.SAC, engine=engine)
        with Session(engine) as session:
            phase = session.get_one(AimbatPhase, phase_id)
            assert len(phase.seismogram_parameters) == 4
        assert count(engine, AimbatSnapshot) == 1

    def test_changed_pick_makes_quality_invalid(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        actions.add_data(fiji, DataType.SAC, engine=engine)
        with Session(engine) as session:
            event_id = session.exec(select(AimbatEvent.id)).one()
        phase_id = actions.add_phase(event_id, "P", "Z", engine=engine)
        actions.prepare_iccs(phase_id, engine=engine)
        _edit(fiji[0], t0=Timedelta(seconds=100))
        (change,) = actions.add_data(fiji, DataType.SAC, engine=engine).pick_changes
        with Session(engine) as session:
            validity = Validity.read(session, phase_id)
            assert not validity.iccs_cc(phase_id, change.seismogram_id)


def _station_pair(tmp_path: Path) -> tuple[Path, Path]:
    """One station's data sources in two events, with the same coordinates."""
    first, second = (
        _copy(sorted((ICCS_EVENTS_DIR / name).glob("AK.BWN*")), tmp_path / name)[0]
        for name in ("iraq", "solomon_islands")
    )
    return first, second


class TestStationCoordinates:
    """A station placed within `station_coordinate_tolerance` keeps its record."""

    @pytest.mark.parametrize(
        "headers",
        [{"stla": 0.0005}, {"stel": 50.0}],
        ids=["horizontal", "elevation"],
    )
    def test_within_the_tolerance_keeps_the_stored_station(
        self, engine: Engine, tmp_path: Path, headers: dict[str, float]
    ) -> None:
        first, second = _station_pair(tmp_path)
        native = SAC.from_file(second).native
        _edit(second, **{k: getattr(native, k) + v for k, v in headers.items()})
        actions.add_data([first], DataType.SAC, engine=engine)
        with Session(engine) as session:
            (before,) = session.exec(select(AimbatStation)).all()
            before = before.model_copy()

        messages: list[str] = []
        sink = logger.add(lambda m: messages.append(m.record["message"]), level="INFO")
        try:
            actions.add_data([second], DataType.SAC, engine=engine)
        finally:
            logger.remove(sink)

        with Session(engine) as session:
            (after,) = session.exec(select(AimbatStation)).all()
            assert (after.latitude, after.longitude, after.elevation) == (
                before.latitude,
                before.longitude,
                before.elevation,
            )
            assert count(engine, AimbatSeismogram) == 2
        assert any("Keeping the stored coordinates" in m for m in messages)

    @pytest.mark.parametrize(
        "headers",
        [{"stla": 0.1}, {"stel": 150.0}],
        ids=["horizontal", "elevation"],
    )
    def test_beyond_the_tolerance_is_refused(
        self, engine: Engine, tmp_path: Path, headers: dict[str, float]
    ) -> None:
        first, second = _station_pair(tmp_path)
        native = SAC.from_file(second).native
        _edit(second, **{k: getattr(native, k) + v for k, v in headers.items()})
        actions.add_data([first], DataType.SAC, engine=engine)
        with pytest.raises(
            ValueError,
            match=rf"{re.escape(str(first))}, beyond the tolerance of 100 m",
        ):
            actions.add_data([second], DataType.SAC, engine=engine)
        assert count(engine, AimbatSeismogram) == 1

    def test_the_tolerance_is_a_setting(
        self, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "station_coordinate_tolerance", 10.0)
        first, second = _station_pair(tmp_path)
        _edit(second, stel=getattr(SAC.from_file(second).native, "stel") + 50.0)
        actions.add_data([first], DataType.SAC, engine=engine)
        with pytest.raises(ValueError, match="beyond the tolerance of 10 m"):
            actions.add_data([second], DataType.SAC, engine=engine)


class TestStoredSource:
    def test_not_looked_up_when_nothing_moved(
        self,
        engine: Engine,
        tmp_path: Path,
        fiji: list[Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A matching station or event does not look up its earlier data source."""

        def unused(*_: object) -> Callable[[], str]:
            def name() -> str:
                raise AssertionError("The stored data source was looked up.")

            return name

        monkeypatch.setattr(_data, "_stored_source", unused)
        sources = [*_station_pair(tmp_path), *fiji]
        actions.add_data(sources, DataType.SAC, engine=engine)
        assert count(engine, AimbatSeismogram) == len(sources)


class TestRefusals:
    def test_moved_event(self, engine: Engine, fiji: list[Path]) -> None:
        depth = SAC.from_file(fiji[1]).native.evdp
        assert depth is not None
        _edit(fiji[1], evdp=depth + 1)
        with pytest.raises(ValueError, match=rf"{re.escape(str(fiji[0]))}: depth"):
            actions.add_data(fiji, DataType.SAC, engine=engine)
        assert count(engine, AimbatEvent) == 0

    def test_re_add_with_another_event(
        self, engine: Engine, fiji: list[Path], tmp_path: Path
    ) -> None:
        actions.add_data(fiji[:1], DataType.SAC, engine=engine)
        other = _copy(sorted((ICCS_EVENTS_DIR / "iraq").glob("*"))[:1], tmp_path / "o")
        actions.add_data(other, DataType.SAC, engine=engine)
        with Session(engine) as session:
            iraq = session.exec(
                select(AimbatEvent.id).order_by(AimbatEvent.time.desc())  # type: ignore[attr-defined]
            ).first()
        with pytest.raises(ValueError, match="linked to another station or event"):
            actions.add_data(fiji[:1], DataType.SAC, event_id=iraq, engine=engine)

    @pytest.mark.parametrize(
        "sources",
        [
            [
                THREE_COMPONENT_FIJI / "IU.COLA.00.BHZ",
                THREE_COMPONENT_FIJI / "IU.COLA.10.BHZ",
            ],
            [
                THREE_COMPONENT_EVENTS_DIR / "central_peru" / "TA.POKR.--.BHN",
                THREE_COMPONENT_EVENTS_DIR
                / "special"
                / "rotated_as_bhn"
                / "TA.POKR.--.BHN",
            ],
        ],
        ids=["two-locations", "second-source"],
    )
    def test_second_seismogram_for_a_component(
        self, engine: Engine, tmp_path: Path, sources: list[Path]
    ) -> None:
        paths = [_copy([s], tmp_path / str(i))[0] for i, s in enumerate(sources)]
        with pytest.raises(ValueError, match="one seismogram per event"):
            actions.add_data(paths, DataType.SAC, engine=engine)
        assert count(engine, AimbatSeismogram) == 0

    def test_channel_without_a_component(
        self, engine: Engine, fiji: list[Path]
    ) -> None:
        _edit(fiji[0], kcmpnm="BH")
        with pytest.raises(ValidationError):
            actions.add_data(fiji, DataType.SAC, engine=engine)
        assert count(engine, AimbatSeismogram) == 0


def _pick_entries(
    engine: Engine, phase: str, offset: Timedelta = Timedelta(0)
) -> list[dict[str, str]]:
    """One `JSON_PICKS` entry per seismogram, at its stored P pick plus `offset`."""
    picks = _picks(engine)
    with Session(engine) as session:
        return [
            {
                "network": s.station.network,
                "station": s.station.name,
                "location": s.station.location,
                "channel": s.station.channel,
                "event_time": s.event.time.isoformat(),
                "phase": phase,
                "time": (picks[(s.id, "P")] + offset).isoformat(),
            }
            for s in session.exec(select(AimbatSeismogram)).all()
        ]


def _pick_file(path: Path, entries: list[dict[str, str]]) -> Path:
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


class TestJsonPicks:
    @pytest.fixture
    def loaded(self, engine: Engine, fiji: list[Path]) -> Engine:
        actions.add_data(fiji, DataType.SAC, engine=engine)
        return engine

    def test_picks_are_written_to_the_named_seismograms(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        entries = _pick_entries(loaded, "S", Timedelta(seconds=5))
        sources = count(loaded, AimbatDataSource)
        result = actions.add_data(
            [_pick_file(tmp_path / "picks.json", entries)],
            DataType.JSON_PICKS,
            engine=loaded,
        )
        assert not result.sources
        assert len(result.pick_changes) == len(entries)
        picks = _picks(loaded)
        for change in result.pick_changes:
            assert picks[(change.seismogram_id, "S")] == change.time
            assert change.channel.endswith(".BHZ")
        assert count(loaded, AimbatDataSource) == sources

    def test_later_command_moves_a_pick(self, loaded: Engine, tmp_path: Path) -> None:
        entries = _pick_entries(loaded, "P", Timedelta(seconds=1))[:1]
        (change,) = actions.add_data(
            [_pick_file(tmp_path / "picks.json", entries)],
            DataType.JSON_PICKS,
            engine=loaded,
        ).pick_changes
        assert change.previous == change.time - Timedelta(seconds=1)
        assert _picks(loaded)[(change.seismogram_id, "P")] == change.time

    def test_event_time_within_the_tolerance(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        (entry,) = _pick_entries(loaded, "S")[:1]
        jittered = Timestamp(entry["event_time"]) + settings.event_duplicate_tolerance
        entry["event_time"] = jittered.isoformat()
        path = _pick_file(tmp_path / "picks.json", [entry])
        (change,) = actions.add_data(
            [path], DataType.JSON_PICKS, engine=loaded
        ).pick_changes
        assert _picks(loaded)[(change.seismogram_id, "S")] == change.time

    def test_dry_run_stores_nothing(self, loaded: Engine, tmp_path: Path) -> None:
        path = _pick_file(tmp_path / "picks.json", _pick_entries(loaded, "S"))
        result = actions.add_data(
            [path], DataType.JSON_PICKS, dry_run=True, engine=loaded
        )
        assert result.pick_changes
        assert "S" not in {name for _, name in _picks(loaded)}

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_non_standard_phase_name_is_stored_with_a_warning(
        self, loaded: Engine, tmp_path: Path, dry_run: bool
    ) -> None:
        entries = _pick_entries(loaded, "Sfoo") + _pick_entries(loaded, "S")
        result = actions.add_data(
            [_pick_file(tmp_path / "picks.json", entries)],
            DataType.JSON_PICKS,
            dry_run=dry_run,
            engine=loaded,
        )
        assert {c.phase_name for c in result.pick_changes} == {"S", "Sfoo"}
        assert result.warnings == [
            "Phase name 'Sfoo' is not in the IASPEI standard phase list."
        ]

    def test_warning_is_logged(
        self, loaded: Engine, tmp_path: Path, logged_warnings: list[str]
    ) -> None:
        result = actions.add_data(
            [_pick_file(tmp_path / "picks.json", _pick_entries(loaded, "Sfoo"))],
            DataType.JSON_PICKS,
            engine=loaded,
        )
        assert result.warnings
        assert set(result.warnings) <= set(logged_warnings)

    def test_moved_non_standard_pick_gives_a_warning(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        path = tmp_path / "picks.json"
        actions.add_data(
            [_pick_file(path, _pick_entries(loaded, "Sfoo"))],
            DataType.JSON_PICKS,
            engine=loaded,
        )
        moved = _pick_entries(loaded, "Sfoo", Timedelta(seconds=1))[:1]
        result = actions.add_data(
            [_pick_file(path, moved)], DataType.JSON_PICKS, engine=loaded
        )
        (change,) = result.pick_changes
        assert change.previous is not None
        assert result.warnings == [
            "Phase name 'Sfoo' is not in the IASPEI standard phase list."
        ]

    def test_unchanged_picks_give_no_warning(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        path = _pick_file(tmp_path / "picks.json", _pick_entries(loaded, "Sfoo"))
        actions.add_data([path], DataType.JSON_PICKS, engine=loaded)
        result = actions.add_data([path], DataType.JSON_PICKS, engine=loaded)
        assert not result.pick_changes
        assert not result.warnings

    def test_phases_ignores_other_entries(self, loaded: Engine, tmp_path: Path) -> None:
        unknown = dict(_pick_entries(loaded, "S")[0], station="NOPE")
        path = _pick_file(tmp_path / "picks.json", [unknown])
        result = actions.add_data(
            [path], DataType.JSON_PICKS, phases=["P"], engine=loaded
        )
        assert not result.pick_changes

    def test_same_time_from_two_files_is_one_pick(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        entries = _pick_entries(loaded, "S")[:1]
        paths = [_pick_file(tmp_path / f"{i}.json", entries) for i in range(2)]
        result = actions.add_data(paths, DataType.JSON_PICKS, engine=loaded)
        assert len(result.pick_changes) == 1

    def test_two_times_from_two_files_are_refused(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        first, second = (
            _pick_file(
                tmp_path / f"{i}.json",
                _pick_entries(loaded, "S", Timedelta(seconds=i))[:1],
            )
            for i in range(2)
        )
        for dry_run in (True, False):
            with pytest.raises(
                ValueError,
                match=rf"{re.escape(str(first))} and {re.escape(str(second))} give "
                + "two times for phase S",
            ):
                actions.add_data(
                    [first, second],
                    DataType.JSON_PICKS,
                    dry_run=dry_run,
                    engine=loaded,
                )
        assert "S" not in {name for _, name in _picks(loaded)}

    def test_two_times_in_one_file_are_refused(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        entries = _pick_entries(loaded, "S")[:1]
        entries += _pick_entries(loaded, "S", Timedelta(seconds=1))[:1]
        path = _pick_file(tmp_path / "picks.json", entries)
        with pytest.raises(ValueError, match="entry 0 and .* in entry 1"):
            actions.add_data([path], DataType.JSON_PICKS, engine=loaded)

    def test_pick_without_a_seismogram_is_refused(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        entries = _pick_entries(loaded, "S")
        entries[-1]["station"] = "NOPE"
        path = _pick_file(tmp_path / "picks.json", entries)
        with pytest.raises(ValueError, match="matches no seismogram"):
            actions.add_data([path], DataType.JSON_PICKS, engine=loaded)
        assert "S" not in {name for _, name in _picks(loaded)}

    def test_pick_with_several_seismograms_is_refused(
        self,
        engine: Engine,
        fiji: list[Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (near,) = _copy(fiji[:1], tmp_path / "near")
        sac = SAC.from_file(near)
        assert sac.timestamps.o is not None
        sac.timestamps.o = sac.timestamps.o + Timedelta(milliseconds=50)
        sac.write(near)
        monkeypatch.setattr(settings, "event_duplicate_strict", True)
        actions.add_data([fiji[0], near], DataType.SAC, engine=engine)
        monkeypatch.setattr(settings, "event_duplicate_strict", False)
        path = _pick_file(tmp_path / "picks.json", _pick_entries(engine, "S")[:1])
        with pytest.raises(ValueError, match="matches 2 seismograms"):
            actions.add_data([path], DataType.JSON_PICKS, engine=engine)

    def test_pick_after_the_end_is_refused(
        self, loaded: Engine, tmp_path: Path
    ) -> None:
        entries = _pick_entries(loaded, "S", Timedelta(days=1))[:1]
        path = _pick_file(tmp_path / "picks.json", entries)
        with pytest.raises(ValueError, match="after the end of its seismogram"):
            actions.add_data([path], DataType.JSON_PICKS, engine=loaded)

    @pytest.mark.parametrize("record", ["station_id", "event_id"])
    def test_station_or_event_id_is_refused(
        self, loaded: Engine, tmp_path: Path, record: str
    ) -> None:
        path = _pick_file(tmp_path / "picks.json", _pick_entries(loaded, "S"))
        with Session(loaded) as session:
            seismogram = first(session, AimbatSeismogram)
            record_id = getattr(seismogram, record)
        with pytest.raises(ValueError, match="does not apply"):
            actions.add_data(
                [path], DataType.JSON_PICKS, engine=loaded, **{record: record_id}
            )
