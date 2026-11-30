"""Which derived values stay valid after a parameter change.

Each case seeds live quality for one phase, changes one parameter, and checks
what is still valid afterwards. The tables below are the rules. Seeding and
observing each go through a single helper (`_seed`, `_observe`), so a change
of mechanism means porting those two functions and leaving the tables alone.

A result stays valid while the inputs it was computed from are unchanged. For
the MCCC results those inputs are the window, taper and bandpass, the MCCC
parameters, and the pick and polarity of the seismograms that took part in
the run. Selection, `min_cc` and `completed` are not among them.

Every change is made in three situations, which must agree:

- `orm`: the attribute is assigned and the session committed, as the ICCS and
  MCCC write-back and `toggle_phase_completed` do.
- `api`: through `set_phase_parameters` or `set_seismogram_parameters`, with
  no snapshot holding the seeded results.
- `api_with_snapshot`: the same, with a snapshot of the seeded state to
  restore from.

Each rule also says which of the phase's digests change: `tracked` (every
parameter that is not bookkeeping, and each member's initial pick) and
`instance` (what a built ICCS instance reflects).

The seeded members have no refined pick, so their initial pick is the pick
the results were computed from, and changing it follows the pick rules.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, get_args

import pytest
from pandas import Timedelta
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from aimbat.core import (
    add_phase,
    set_phase_parameters,
    set_seismogram_parameters,
)
from aimbat.core._snapshot import create_snapshot
from aimbat.core._validity import Validity, compute_digests, encode_members
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseQuality,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramQuality,
    AimbatStation,
)
from aimbat.types import PhaseParameter, SeismogramParameter

type Situation = Literal["orm", "api", "api_with_snapshot"]
_SITUATIONS: tuple[Situation, ...] = get_args(Situation.__value__)

# What can stay valid after a change.
_NOTHING: frozenset[str] = frozenset()
_OTHER_ICCS = frozenset({"other_iccs"})
_ICCS = frozenset({"target_iccs", "other_iccs"})
_MCCC = frozenset({"mccc"})
_EVERYTHING = _ICCS | _MCCC

# Which digests a change moves.
_UNCHANGED: frozenset[str] = frozenset()
_TRACKED = frozenset({"tracked"})
_INSTANCE = frozenset({"tracked", "instance"})


@dataclass(frozen=True)
class Rule:
    """What stays valid after a change, and which digests it moves."""

    survives: frozenset[str]
    digests: frozenset[str]


_CHANGES_THE_STACK = Rule(_NOTHING, _INSTANCE)
_CHANGES_MCCC_ONLY = Rule(_ICCS, _TRACKED)

PHASE_RULES: dict[PhaseParameter, Rule] = {
    PhaseParameter.WINDOW_PRE: _CHANGES_THE_STACK,
    PhaseParameter.WINDOW_POST: _CHANGES_THE_STACK,
    PhaseParameter.RAMP_WIDTH: _CHANGES_THE_STACK,
    PhaseParameter.BANDPASS_APPLY: _CHANGES_THE_STACK,
    PhaseParameter.BANDPASS_FMIN: _CHANGES_THE_STACK,
    PhaseParameter.BANDPASS_FMAX: _CHANGES_THE_STACK,
    PhaseParameter.CORNERS: _CHANGES_THE_STACK,
    PhaseParameter.MCCC_DAMP: _CHANGES_MCCC_ONLY,
    PhaseParameter.MCCC_MIN_CC: _CHANGES_MCCC_ONLY,
    PhaseParameter.MIN_CC: Rule(_EVERYTHING, _TRACKED),
    PhaseParameter.COMPLETED: Rule(_EVERYTHING, _UNCHANGED),
}

# Keyed by (parameter, target selected, target in the MCCC run).
#
# A pick or polarity change on a member outside the stack leaves the other
# members' `iccs_cc` alone, and one outside the MCCC run leaves the MCCC
# results alone.
_PICK_OR_POLARITY: dict[tuple[bool, bool], Rule] = {
    (True, True): Rule(_NOTHING, _INSTANCE),
    (True, False): Rule(_MCCC, _INSTANCE),
    (False, True): Rule(_OTHER_ICCS, _INSTANCE),
    (False, False): Rule(_OTHER_ICCS | _MCCC, _INSTANCE),
}
# Selection changes the stack, so no `iccs_cc` survives, but it is not an
# input to MCCC, so the MCCC results always stay.
_SELECTION: dict[tuple[bool, bool], Rule] = {
    (selected, in_mccc): Rule(_MCCC, _INSTANCE)
    for selected in (True, False)
    for in_mccc in (True, False)
}

SEISMOGRAM_RULES: dict[tuple[SeismogramParameter, bool, bool], Rule] = {
    (name, *state): rule
    for name, rules in (
        (SeismogramParameter.FLIP, _PICK_OR_POLARITY),
        (SeismogramParameter.REFINED_PICK, _PICK_OR_POLARITY),
        (SeismogramParameter.SELECT, _SELECTION),
    )
    for state, rule in rules.items()
}


# An initial pick change, as `data add` makes it, follows the pick rules.
INITIAL_PICK_RULES = _PICK_OR_POLARITY


@dataclass(frozen=True)
class Seeded:
    """The phase under test, the member whose parameters change, and the
    digests when seeded."""

    phase_id: uuid.UUID
    target_id: uuid.UUID
    tracked: str
    instance: str


def _seed(
    engine: Engine,
    situation: Situation,
    *,
    selected: bool = True,
    in_mccc: bool = True,
) -> Seeded:
    """Give one phase a full set of valid live quality values.

    Args:
        engine: Engine of a project with data loaded.
        situation: Decides whether a snapshot of the seeded state is taken.
        selected: Whether the target member is selected.
        in_mccc: Whether the target member took part in the MCCC run that the
            seeded results stand for.
    """
    with Session(engine) as session:
        # Ordered so the same seismogram is the target on every run.
        target = session.exec(
            select(AimbatSeismogram)
            .join(AimbatEvent)
            .join(AimbatStation)
            .order_by(
                col(AimbatEvent.time),
                col(AimbatStation.network),
                col(AimbatStation.name),
            )
        ).first()
        assert target is not None
        phase = add_phase(session, target.event_id, "P", "Z")
        session.refresh(phase)
        members = phase.seismogram_parameters
        assert len(members) >= 3
        next(m for m in members if m.seismogram_id == target.id).select = selected
        session.commit()

        digests = compute_digests(session, phase.id)[phase.id]
        in_run = {
            m.seismogram_id for m in members if in_mccc or m.seismogram_id != target.id
        }
        for member in members:
            quality = AimbatSeismogramQuality.model_validate(
                {
                    "seismogram_parameters_id": member.id,
                    "iccs_cc": 0.9,
                    "iccs_fingerprint": digests.seismogram_cc[member.seismogram_id],
                }
            )
            if member.seismogram_id in in_run:
                quality.mccc_cc_mean = 0.8
                quality.mccc_cc_std = 0.1
                quality.mccc_error = Timedelta(seconds=0.01)
            session.add(quality)
        if phase.quality is not None:
            session.delete(phase.quality)
            session.flush()
        session.add(
            AimbatPhaseQuality.model_validate(
                {
                    "phase_id": phase.id,
                    "mccc_rmse": Timedelta(seconds=0.02),
                    "mccc_members": encode_members(in_run),
                    "mccc_fingerprint": digests.mccc(in_run),
                }
            )
        )
        session.commit()
        if situation == "api_with_snapshot":
            create_snapshot(session, phase)
            session.commit()

        validity = Validity.read(session, phase.id)
        assert validity.mccc(phase.id)
        assert all(validity.iccs_cc(phase.id, m.seismogram_id) for m in members)
        return Seeded(
            phase_id=phase.id,
            target_id=target.id,
            tracked=digests.tracked,
            instance=digests.instance,
        )


def _observe(engine: Engine, seeded: Seeded) -> tuple[frozenset[str], frozenset[str]]:
    """Report what is still valid, and which digests moved."""
    with Session(engine) as session:
        validity = Validity.read(session, seeded.phase_id)
        digests = validity.digests(seeded.phase_id)
        other_iccs = {
            validity.iccs_cc(seeded.phase_id, seismogram_id)
            for seismogram_id in digests.seismogram_cc
            if seismogram_id != seeded.target_id
        }
        # The rules take for granted that the other members are alike.
        assert len(other_iccs) == 1, "Only some of the other members' iccs_cc."

        survives = {
            "target_iccs": validity.iccs_cc(seeded.phase_id, seeded.target_id),
            "other_iccs": other_iccs.pop(),
            "mccc": validity.mccc(seeded.phase_id),
        }
        moved = {
            "tracked": digests.tracked != seeded.tracked,
            "instance": digests.instance != seeded.instance,
        }
        return (
            frozenset(name for name, kept in survives.items() if kept),
            frozenset(name for name, changed in moved.items() if changed),
        )


_NEW_VALUE: dict[str, Callable[[Any], Any]] = {
    "completed": lambda value: not value,
    "ramp_width": lambda value: value + 0.05,
    "window_pre": lambda value: value - Timedelta(seconds=1),
    "window_post": lambda value: value + Timedelta(seconds=1),
    "bandpass_apply": lambda value: not value,
    "bandpass_fmin": lambda value: value + 0.01,
    "bandpass_fmax": lambda value: value + 0.5,
    "corners": lambda value: value + 1,
    "min_cc": lambda value: value / 2 + 0.1,
    "mccc_damp": lambda value: value + 0.5,
    "mccc_min_cc": lambda value: value / 2 + 0.1,
    "flip": lambda value: not value,
    "select": lambda value: not value,
}
"""A valid value for each parameter that differs from the current one."""


def _initial_pick(session: Session, seeded: Seeded) -> AimbatPick:
    phase = session.get_one(AimbatPhase, seeded.phase_id)
    return session.exec(
        select(AimbatPick)
        .where(AimbatPick.seismogram_id == seeded.target_id)
        .where(AimbatPick.phase_name == phase.name)
    ).one()


def _change_phase_parameter(
    engine: Engine, seeded: Seeded, name: PhaseParameter, situation: Situation
) -> None:
    with Session(engine) as session:
        phase = session.get_one(AimbatPhase, seeded.phase_id)
        value = _NEW_VALUE[name](getattr(phase.parameters, name))
        if situation == "orm":
            setattr(phase.parameters, name, value)
        else:
            set_phase_parameters(session, phase.id, {name: value})
        session.commit()


def _change_seismogram_parameter(
    engine: Engine, seeded: Seeded, name: SeismogramParameter, situation: Situation
) -> None:
    with Session(engine) as session:
        member = session.exec(
            select(AimbatSeismogramParameters)
            .where(AimbatSeismogramParameters.phase_id == seeded.phase_id)
            .where(AimbatSeismogramParameters.seismogram_id == seeded.target_id)
        ).one()
        if name == SeismogramParameter.REFINED_PICK:
            value = _initial_pick(session, seeded).time + Timedelta(seconds=1)
        else:
            value = _NEW_VALUE[name](getattr(member, name))
        if situation == "orm":
            setattr(member, name, value)
        else:
            set_seismogram_parameters(
                session, seeded.phase_id, [seeded.target_id], {name: value}
            )
        session.commit()


@pytest.mark.parametrize("situation", _SITUATIONS)
class TestValidityRules:
    """Changing a parameter leaves exactly what its rule says."""

    # Parametrised over the enum, not the table, so a new parameter fails
    # here until it has a rule.
    @pytest.mark.parametrize("name", list(PhaseParameter))
    def test_phase_parameter(
        self, loaded_engine: Engine, name: PhaseParameter, situation: Situation
    ) -> None:
        """A phase parameter change."""
        rule = PHASE_RULES[name]
        seeded = _seed(loaded_engine, situation)

        _change_phase_parameter(loaded_engine, seeded, name, situation)

        assert _observe(loaded_engine, seeded) == (rule.survives, rule.digests)

    @pytest.mark.parametrize("in_mccc", [True, False], ids=["in-mccc", "not-in-mccc"])
    @pytest.mark.parametrize("selected", [True, False], ids=["selected", "deselected"])
    @pytest.mark.parametrize("name", list(SeismogramParameter))
    def test_seismogram_parameter(
        self,
        loaded_engine: Engine,
        name: SeismogramParameter,
        selected: bool,
        in_mccc: bool,
        situation: Situation,
    ) -> None:
        """A seismogram parameter change, by the state the member was in."""
        rule = SEISMOGRAM_RULES[name, selected, in_mccc]
        seeded = _seed(loaded_engine, situation, selected=selected, in_mccc=in_mccc)

        _change_seismogram_parameter(loaded_engine, seeded, name, situation)

        assert _observe(loaded_engine, seeded) == (rule.survives, rule.digests)

    @pytest.mark.parametrize("in_mccc", [True, False], ids=["in-mccc", "not-in-mccc"])
    @pytest.mark.parametrize("selected", [True, False], ids=["selected", "deselected"])
    def test_initial_pick(
        self,
        loaded_engine: Engine,
        selected: bool,
        in_mccc: bool,
        situation: Situation,
    ) -> None:
        """An initial pick change, by the state the member was in."""
        rule = INITIAL_PICK_RULES[selected, in_mccc]
        seeded = _seed(loaded_engine, situation, selected=selected, in_mccc=in_mccc)

        with Session(loaded_engine) as session:
            pick = _initial_pick(session, seeded)
            pick.time = pick.time + Timedelta(seconds=1)
            session.commit()

        assert _observe(loaded_engine, seeded) == (rule.survives, rule.digests)
