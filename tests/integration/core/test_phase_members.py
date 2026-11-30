"""Phases and their members: creation, deletion, and what ICCS works on."""

import shutil
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pandas import Timedelta
from phase_db import (
    add_sac_seismograms,
    db,
    make_event,
    make_pick,
    make_seismogram,
    session,
)
from pydantic import ValidationError
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select
from testkit.fixtures import ICCS_EVENTS_DIR

from aimbat.core import (
    AmbiguousPhaseError,
    NoSeismogramsError,
    add_phase,
    create_iccs_instance,
    create_member_parameters,
    delete_phase,
    resolve_phase,
    run_iccs,
)
from aimbat.core._validity import Validity
from aimbat.models import (
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
)

__all__ = ["db", "session"]


def _member_ids(session: Session, phase: AimbatPhase) -> set[UUID]:
    return set(
        session.exec(
            select(AimbatSeismogramParameters.seismogram_id).where(
                AimbatSeismogramParameters.phase_id == phase.id
            )
        ).all()
    )


class TestMembers:
    def test_phase_add_creates_parameters_for_its_component_only(
        self, session: Session
    ) -> None:
        ev = make_event(session)
        z = make_seismogram(session, ev, "AAA", "BHZ")
        make_seismogram(session, ev, "AAA", "BHT")
        phase = add_phase(session, ev.id, "P", "Z")
        assert _member_ids(session, phase) == {z.id}

    def test_creates_nothing_twice(self, session: Session) -> None:
        ev = make_event(session)
        make_seismogram(session, ev, "AAA")
        phase = add_phase(session, ev.id, "P", "Z")
        assert create_member_parameters(session, phase) == 0

    def test_new_member_gets_parameters_in_existing_phase(
        self, session: Session
    ) -> None:
        ev = make_event(session)
        make_seismogram(session, ev, "AAA")
        phase = add_phase(session, ev.id, "P", "Z")
        late = make_seismogram(session, ev, "BBB")
        assert create_member_parameters(session, phase) == 1
        assert late.id in _member_ids(session, phase)

    def test_seismogram_of_another_event_is_not_a_member(
        self, session: Session
    ) -> None:
        ev = make_event(session)
        other = make_event(session, time=ev.time + Timedelta(days=1))
        make_seismogram(session, ev, "AAA")
        stranger = make_seismogram(session, other, "BBB")
        phase = add_phase(session, ev.id, "P", "Z")
        assert stranger.id not in _member_ids(session, phase)

    def test_same_phase_on_two_components(self, session: Session) -> None:
        ev = make_event(session)
        q = make_seismogram(session, ev, "AAA", "BHQ")
        t = make_seismogram(session, ev, "AAA", "BHT")
        on_q = add_phase(session, ev.id, "SKS", "Q")
        on_t = add_phase(session, ev.id, "SKS", "T")
        assert _member_ids(session, on_q) == {q.id}
        assert _member_ids(session, on_t) == {t.id}


class TestAddPhaseRefusals:
    def test_duplicate(self, session: Session) -> None:
        ev = make_event(session)
        make_seismogram(session, ev, "AAA")
        add_phase(session, ev.id, "P", "Z")
        with pytest.raises(ValueError, match="already has phase"):
            add_phase(session, ev.id, "P", "Z")

    def test_no_members_names_the_components(self, session: Session) -> None:
        ev = make_event(session)
        make_seismogram(session, ev, "AAA", "BHT")
        with pytest.raises(ValueError, match="Its components: T"):
            add_phase(session, ev.id, "P", "Z")
        assert not session.exec(select(AimbatPhase)).all()

    def test_invalid_name(self, session: Session) -> None:
        ev = make_event(session)
        make_seismogram(session, ev, "AAA")
        with pytest.raises(ValidationError):
            add_phase(session, ev.id, "P P", "Z")

    def test_unknown_event(self, session: Session) -> None:
        with pytest.raises(NoResultFound):
            add_phase(session, uuid4(), "P", "Z")


class TestResolvePhase:
    @pytest.fixture
    def event_id(self, session: Session) -> UUID:
        """An event with P on Z, and SKS on Q and T."""
        ev = make_event(session)
        for channel in ("BHZ", "BHQ", "BHT"):
            make_seismogram(session, ev, "AAA", channel)
        add_phase(session, ev.id, "P", "Z")
        add_phase(session, ev.id, "SKS", "Q")
        add_phase(session, ev.id, "SKS", "T")
        return ev.id

    @pytest.mark.parametrize(
        ("name", "component", "expected"),
        [
            ("P", None, ("P", "Z")),
            (None, "Q", ("SKS", "Q")),
            ("SKS", "T", ("SKS", "T")),
        ],
    )
    def test_selects_one_phase(
        self,
        session: Session,
        event_id: UUID,
        name: str | None,
        component: str | None,
        expected: tuple[str, str],
    ) -> None:
        phase = resolve_phase(session, event_id, name, component)
        assert (phase.name, phase.component) == expected

    @pytest.mark.parametrize(("name", "component"), [(None, None), ("SKS", None)])
    def test_several_matches_are_ambiguous(
        self, session: Session, event_id: UUID, name: str | None, component: str | None
    ) -> None:
        with pytest.raises(AmbiguousPhaseError):
            resolve_phase(session, event_id, name, component)

    def test_no_match(self, session: Session, event_id: UUID) -> None:
        with pytest.raises(NoResultFound):
            resolve_phase(session, event_id, "P", "T")


class TestDeletePhase:
    def test_keeps_picks_and_seismograms(self, session: Session) -> None:
        ev = make_event(session)
        seismogram = make_seismogram(session, ev, "AAA")
        make_pick(session, seismogram, "P")
        phase = add_phase(session, ev.id, "P", "Z")
        delete_phase(session, phase.id)
        assert not session.exec(select(AimbatSeismogramParameters)).all()
        assert session.exec(select(AimbatPick)).one().seismogram_id == seismogram.id
        assert session.get(AimbatSeismogram, seismogram.id) is not None


@pytest.fixture
def sac_paths(tmp_path: Path) -> list[Path]:
    """Copies of the SAC files of one testkit event."""
    event_dir = next(d for d in sorted(ICCS_EVENTS_DIR.iterdir()) if d.is_dir())
    paths = []
    for path in sorted(event_dir.glob("*.BHZ"))[:6]:
        paths.append(Path(shutil.copy(path, tmp_path / path.name)))
    return paths


class TestIccs:
    def test_instance_holds_the_members_with_an_initial_pick(
        self, session: Session, sac_paths: list[Path]
    ) -> None:
        seismograms = add_sac_seismograms(session, sac_paths)
        unpicked = seismograms[0]
        session.delete(unpicked.picks[0])
        session.flush()
        phase = add_phase(session, seismograms[0].event_id, "P", "Z")

        bound = create_iccs_instance(session, phase)
        in_instance = {s.extra["id"] for s in bound.iccs.seismograms}
        assert in_instance == {s.id for s in seismograms[1:]}

        validity = Validity.read(session, phase.id)
        assert not validity.iccs_cc(phase.id, unpicked.id)
        assert all(validity.iccs_cc(phase.id, s.id) for s in seismograms[1:])

    def test_no_member_with_a_pick(
        self, session: Session, sac_paths: list[Path]
    ) -> None:
        seismograms = add_sac_seismograms(session, sac_paths)
        for seismogram in seismograms:
            session.delete(seismogram.picks[0])
        session.flush()
        phase = add_phase(session, seismograms[0].event_id, "P", "Z")
        with pytest.raises(NoSeismogramsError):
            create_iccs_instance(session, phase)

    def test_run_writes_refined_picks_with_valid_quality(
        self, session: Session, sac_paths: list[Path]
    ) -> None:
        seismograms = add_sac_seismograms(session, sac_paths)
        phase = add_phase(session, seismograms[0].event_id, "P", "Z")
        bound = create_iccs_instance(session, phase)
        run_iccs(session, phase, bound.iccs, autoflip=False, autoselect=False)
        session.refresh(phase)
        assert all(m.refined_pick is not None for m in phase.seismogram_parameters)
        validity = Validity.read(session, phase.id)
        assert all(validity.iccs_cc(phase.id, s.id) for s in seismograms)
