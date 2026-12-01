"""The parameter specs against the algorithms they describe.

Each case changes one input of a phase, rebuilds the ICCS instance and runs
MCCC over the members of the original run, without storing anything. A
member's CC value that changes while its seismogram CC digest does not, or
MCCC results that change while the digest of the original run does not, mean
a spec leaves out an input. A digest that changes while the results do not is
allowed: the specs may be cautious.

A parameter with no effect on this phase passes without showing anything, so
the bandpass filter is switched on, and one member is deselected so that
changes to a member outside the stack are covered as well.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from pandas import Timedelta
from project_db import first
from sqlmodel import Session

from aimbat.core import (
    add_phase,
    create_iccs_instance,
    delete_seismogram,
    evict_iccs_cache_entry,
    initial_picks,
)
from aimbat.core._validity import PhaseDigests, compute_digests
from aimbat.models import AimbatEvent, AimbatPhase, AimbatSeismogramParameters
from aimbat.models._parameters import PHASE_PARAMETER_SPECS, SEISMOGRAM_PARAMETER_SPECS

type Change = Callable[[Session, "Seeded"], None]


@dataclass(frozen=True)
class Seeded:
    phase: AimbatPhase
    run: frozenset[uuid.UUID]
    """Members of the original MCCC run, the selected members."""
    selected: uuid.UUID
    """A selected member with an initial pick."""
    deselected: uuid.UUID
    """A deselected member with an initial pick."""


@dataclass(frozen=True)
class Observed:
    digests: PhaseDigests
    ccs: dict[uuid.UUID, float]
    mccc: dict[uuid.UUID, tuple[Any, ...]]
    rmse: Timedelta


def _member(seeded: Seeded, seismogram_id: uuid.UUID) -> AimbatSeismogramParameters:
    return next(
        m
        for m in seeded.phase.seismogram_parameters
        if m.seismogram_id == seismogram_id
    )


def _observe(session: Session, seeded: Seeded) -> Observed:
    session.flush()
    phase = seeded.phase
    evict_iccs_cache_entry(phase.id)
    iccs = create_iccs_instance(session, phase).iccs
    ids = [s.extra["id"] for s in iccs.seismograms]
    ccs = {i: float(cc) for i, cc in zip(ids, iccs.ccs, strict=True)}
    for seismogram, seismogram_id in zip(iccs.seismograms, ids, strict=True):
        seismogram.select = seismogram_id in seeded.run
    result = iccs.run_mccc(
        min_cc=phase.parameters.mccc_min_cc, damping=phase.parameters.mccc_damp
    )
    mccc = {
        ids[index]: (
            result.picks[n],
            result.errors[n],
            result.cc_means[n],
            result.cc_stds[n],
            index in result.refused,
        )
        for n, index in enumerate(result.indices)
    }
    evict_iccs_cache_entry(phase.id)
    return Observed(
        compute_digests(session, phase.id)[phase.id], ccs, mccc, result.rmse
    )


def _toggle(name: str) -> Change:
    def change(session: Session, seeded: Seeded) -> None:
        parameters = seeded.phase.parameters
        setattr(parameters, name, not getattr(parameters, name))

    return change


def _shift(name: str, by: Any) -> Change:
    def change(session: Session, seeded: Seeded) -> None:
        parameters = seeded.phase.parameters
        setattr(parameters, name, getattr(parameters, name) + by)

    return change


PHASE_CHANGES: dict[str, Change] = {
    "completed": _toggle("completed"),
    "ramp_width": _shift("ramp_width", 0.1),
    "window_pre": _shift("window_pre", Timedelta(seconds=-2)),
    "window_post": _shift("window_post", Timedelta(seconds=2)),
    "bandpass_apply": _toggle("bandpass_apply"),
    "bandpass_fmin": _shift("bandpass_fmin", 0.05),
    "bandpass_fmax": _shift("bandpass_fmax", -0.5),
    "corners": _shift("corners", 1),
    "min_cc": _shift("min_cc", 0.2),
    "mccc_damp": _shift("mccc_damp", 0.5),
    "mccc_min_cc": _shift("mccc_min_cc", 0.3),
}


def _member_change(name: str, which: str) -> Change:
    def change(session: Session, seeded: Seeded) -> None:
        member = _member(seeded, getattr(seeded, which))
        if name == "refined_pick":
            (pick,) = (
                time
                for seismogram_id, time in initial_picks(session, seeded.phase).items()
                if seismogram_id == member.seismogram_id
            )
            member.refined_pick = pick + Timedelta(seconds=0.3)
        else:
            setattr(member, name, not getattr(member, name))

    return change


SEISMOGRAM_CHANGES: dict[str, list[str]] = {
    "flip": ["selected", "deselected"],
    "refined_pick": ["selected", "deselected"],
    "select": ["selected", "deselected"],
}


def _move_initial_pick(session: Session, seeded: Seeded) -> None:
    (pick,) = (
        p
        for p in _member(seeded, seeded.selected).seismogram.picks
        if p.phase_name == seeded.phase.name
    )
    pick.time = pick.time + Timedelta(seconds=0.3)


def _delete_initial_pick(session: Session, seeded: Seeded) -> None:
    (pick,) = (
        p
        for p in _member(seeded, seeded.selected).seismogram.picks
        if p.phase_name == seeded.phase.name
    )
    session.delete(pick)


def _delete_member(session: Session, seeded: Seeded) -> None:
    delete_seismogram(session, seeded.selected)
    session.expire(seeded.phase)


OTHER_CHANGES: dict[str, Change] = {
    "move initial pick": _move_initial_pick,
    "delete initial pick": _delete_initial_pick,
    "delete member": _delete_member,
}

CASES: dict[str, Change] = {
    **{f"phase {name}": change for name, change in PHASE_CHANGES.items()},
    **{
        f"{which} {name}": _member_change(name, which)
        for name, whiches in SEISMOGRAM_CHANGES.items()
        for which in whiches
    },
    **OTHER_CHANGES,
}


@pytest.fixture
def seeded(loaded_session: Session) -> Seeded:
    """A phase with the filter on and its last picked member deselected."""
    phase = add_phase(loaded_session, first(loaded_session, AimbatEvent).id, "P", "Z")
    phase.parameters.bandpass_apply = True
    picked = sorted(initial_picks(loaded_session, phase))
    selected, *_, deselected = picked
    _member(Seeded(phase, frozenset(), selected, deselected), deselected).select = False
    loaded_session.flush()
    return Seeded(phase, frozenset(picked[:-1]), selected, deselected)


def test_every_parameter_has_a_case() -> None:
    assert set(PHASE_CHANGES) == set(PHASE_PARAMETER_SPECS)
    assert set(SEISMOGRAM_CHANGES) == set(SEISMOGRAM_PARAMETER_SPECS)


@pytest.mark.parametrize("case", list(CASES))
def test_results_change_only_with_their_digests(
    loaded_session: Session, seeded: Seeded, case: str
) -> None:
    before = _observe(loaded_session, seeded)
    nested = loaded_session.begin_nested()
    CASES[case](loaded_session, seeded)
    after = _observe(loaded_session, seeded)
    nested.rollback()

    for seismogram_id, cc in after.ccs.items():
        if before.ccs.get(seismogram_id, cc) != cc:
            assert (
                after.digests.seismogram_cc[seismogram_id]
                != before.digests.seismogram_cc[seismogram_id]
            ), f"CC of {seismogram_id} changed with the same digest"

    if (after.mccc, after.rmse) != (before.mccc, before.rmse):
        assert after.digests.mccc(seeded.run) != before.digests.mccc(seeded.run), (
            "MCCC results changed with the same digest"
        )


def test_the_cases_change_results(loaded_session: Session, seeded: Seeded) -> None:
    """The comparison above sees a change where one is expected."""
    before = _observe(loaded_session, seeded)
    nested = loaded_session.begin_nested()
    PHASE_CHANGES["window_post"](loaded_session, seeded)
    PHASE_CHANGES["mccc_damp"](loaded_session, seeded)
    after = _observe(loaded_session, seeded)
    nested.rollback()
    assert after.ccs != before.ccs
    assert after.mccc != before.mccc
