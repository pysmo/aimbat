"""Digests of the parameters that derived quality values are computed from.

A quality value (`iccs_cc`, the MCCC results) is valid while the parameters
it was computed from are unchanged. Each value is stored with a digest of
those parameters, and is valid while that digest equals the digest of the
current parameters.

Five digests are kept per phase:

| Digest | Covers |
|---|---|
| stack | phase parameters that are inputs to the stack, the stack inputs of each selected member with an initial pick, and which members have an initial pick |
| seismogram CC | the stack digest, and that member's own stack inputs |
| MCCC | phase parameters that are inputs to MCCC, the MCCC inputs of each member in the run, and which members have an initial pick |
| instance | every seismogram CC digest of the phase |
| tracked | every parameter of the phase and its members, and each member's initial pick |

Which parameter belongs to which digest is read from the parameter specs. A
member's pick enters the stack and MCCC digests as its effective pick: the
refined pick if it is set, otherwise the initial pick. A member without an
initial pick is not processed, so it has no seismogram CC digest and its
stored `iccs_cc` is never valid. Every member with an initial pick is part of
an ICCS instance, selected or not, and the instance resamples all of them to
the finest sampling interval among them, so the stack and MCCC digests list
those members.

## Encoding

A digest is the SHA-256 of a JSON payload, written without whitespace and
with object keys sorted. The payload is a list of the encoding version, the
digest's name and its content. Parameter values are taken as the database
stores them:

- IDs as 32-character lowercase hex,
- durations as integer nanoseconds,
- timestamps as the stored text, to the microsecond,
- booleans as the integers 0 and 1,
- floats as stored.

Members are listed in ascending order of seismogram ID. Any change to what
goes into a payload, or to how a value is written, must bump
`ENCODING_VERSION`.
"""

import hashlib
import json
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, Self

from sqlalchemy import and_, column, select, table
from sqlmodel import Session

from aimbat.models._parameters import (
    PHASE_PARAMETER_SPECS,
    SEISMOGRAM_PARAMETER_SPECS,
    Reach,
)

__all__ = ["Validity"]

ENCODING_VERSION = 3
"""Version of the payload encoding. Part of every digest."""

_REFINED_PICK = "refined_pick"
if _REFINED_PICK not in SEISMOGRAM_PARAMETER_SPECS:
    raise RuntimeError(f"No seismogram parameter named {_REFINED_PICK!r}.")
_INITIAL_PICK = "initial_pick"
_EFFECTIVE_PICK = "pick"

_STACK_PHASE_FIELDS = sorted(
    name for name, spec in PHASE_PARAMETER_SPECS.items() if spec.stack is Reach.PHASE
)
_MCCC_PHASE_FIELDS = sorted(
    name for name, spec in PHASE_PARAMETER_SPECS.items() if spec.mccc is Reach.PHASE
)
_STACK_SEISMOGRAM_FIELDS = sorted(
    name
    for name, spec in SEISMOGRAM_PARAMETER_SPECS.items()
    if spec.stack is Reach.CONDITIONAL
)
_MCCC_SEISMOGRAM_FIELDS = sorted(
    name
    for name, spec in SEISMOGRAM_PARAMETER_SPECS.items()
    if spec.mccc is Reach.CONDITIONAL
)
# A seismogram parameter that is an input to the stack for the whole phase
# decides whether the member is part of the stack.
(_STACK_MEMBERSHIP_FIELD,) = (
    name
    for name, spec in SEISMOGRAM_PARAMETER_SPECS.items()
    if spec.stack is Reach.PHASE
)
_PHASE_FIELDS = sorted(PHASE_PARAMETER_SPECS)
_SEISMOGRAM_FIELDS = sorted(SEISMOGRAM_PARAMETER_SPECS)


@dataclass(frozen=True)
class PhaseInputs:
    """The stored parameters of one phase and its members."""

    phase_id: str
    """Phase ID, as stored."""

    parameters: Mapping[str, Any]
    """Phase parameters by field name, as stored."""

    members: Mapping[str, Mapping[str, Any]]
    """Seismogram parameters by field name, with `initial_pick`, keyed by
    seismogram ID as stored."""


def _digest(name: str, content: Any) -> str:
    payload = json.dumps(
        [ENCODING_VERSION, name, content], separators=(",", ":"), sort_keys=True
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _pick(values: Mapping[str, Any], names: list[str]) -> dict[str, Any]:
    return {name: values[name] for name in names}


def _processing_inputs(values: Mapping[str, Any], names: list[str]) -> dict[str, Any]:
    """A member's inputs to processing, with the effective pick for the refined one."""
    picked = {name: values[name] for name in names if name != _REFINED_PICK}
    if _REFINED_PICK in names:
        refined = values[_REFINED_PICK]
        picked[_EFFECTIVE_PICK] = (
            refined if refined is not None else values[_INITIAL_PICK]
        )
    return picked


@dataclass(frozen=True)
class PhaseDigests:
    """The digests of one phase's parameters.

    The MCCC digest depends on which members took part in the run, so it is
    computed on request with `mccc`.
    """

    inputs: PhaseInputs = field(repr=False)
    picked: tuple[str, ...] = field(repr=False)
    """Stored IDs of the members with an initial pick, in ascending order."""
    stack: str
    seismogram_cc: Mapping[uuid.UUID, str]
    """Seismogram CC digest by seismogram ID, for members with an initial pick."""
    instance: str
    tracked: str

    @classmethod
    def of(cls, inputs: PhaseInputs) -> Self:
        """Compute the digests of a phase's parameters."""
        members = sorted(inputs.members.items())
        picked = [
            (seismogram_id, values)
            for seismogram_id, values in members
            if values[_INITIAL_PICK] is not None
        ]
        picked_ids = tuple(seismogram_id for seismogram_id, _ in picked)
        stack = _digest(
            "stack",
            {
                "phase": inputs.phase_id,
                "parameters": _pick(inputs.parameters, _STACK_PHASE_FIELDS),
                "picked": picked_ids,
                "members": [
                    [
                        seismogram_id,
                        _processing_inputs(values, _STACK_SEISMOGRAM_FIELDS),
                    ]
                    for seismogram_id, values in picked
                    if values[_STACK_MEMBERSHIP_FIELD]
                ],
            },
        )
        seismogram_cc = {
            seismogram_id: _digest(
                "seismogram_cc",
                [
                    stack,
                    seismogram_id,
                    _processing_inputs(values, _STACK_SEISMOGRAM_FIELDS),
                ],
            )
            for seismogram_id, values in picked
        }
        instance = _digest("instance", [inputs.phase_id, list(seismogram_cc.values())])
        tracked = _digest(
            "tracked",
            {
                "phase": inputs.phase_id,
                "parameters": _pick(inputs.parameters, _PHASE_FIELDS),
                "members": [
                    [
                        seismogram_id,
                        _pick(values, [*_SEISMOGRAM_FIELDS, _INITIAL_PICK]),
                    ]
                    for seismogram_id, values in members
                ],
            },
        )
        return cls(
            inputs=inputs,
            picked=picked_ids,
            stack=stack,
            seismogram_cc={
                uuid.UUID(hex=seismogram_id): digest
                for seismogram_id, digest in seismogram_cc.items()
            },
            instance=instance,
            tracked=tracked,
        )

    def mccc(self, members: Collection[uuid.UUID]) -> str:
        """The MCCC digest for a run over the given members, by seismogram ID.

        A seismogram that is not a member of the phase, or has no initial pick,
        counts as changed.
        """
        current = self.inputs.members
        return _digest(
            "mccc",
            {
                "phase": self.inputs.phase_id,
                "parameters": _pick(self.inputs.parameters, _MCCC_PHASE_FIELDS),
                "picked": self.picked,
                "members": [
                    [
                        member,
                        _processing_inputs(current[member], _MCCC_SEISMOGRAM_FIELDS)
                        if member in current
                        and current[member][_INITIAL_PICK] is not None
                        else None,
                    ]
                    for member in sorted({m.hex for m in members})
                ],
            },
        )


type PhaseScope = uuid.UUID | Collection[uuid.UUID] | None
"""One phase, several phases, or every phase (`None`)."""


def _scope_hexes(phases: PhaseScope) -> list[str] | None:
    """The stored IDs of the phases in scope, or `None` for every phase."""
    if phases is None:
        return None
    if isinstance(phases, uuid.UUID):
        return [phases.hex]
    return [phase_id.hex for phase_id in phases]


def read_inputs(
    session: Session, phases: PhaseScope = None
) -> dict[uuid.UUID, PhaseInputs]:
    """Read the stored parameters of one phase, several, or every phase.

    Pending changes in the session are flushed first, so they are included.

    Args:
        session: Database session.
        phases: Phases to read. All phases if `None`.

    Returns:
        The parameters of each phase, keyed by phase ID.
    """
    # `session.connection().execute` does not autoflush.
    session.flush()

    # Untyped columns, so the values come back as stored.
    phase = table("aimbatphase", column("id"), column("name"))
    phase_parameters = table(
        "aimbatphaseparameters",
        column("phase_id"),
        *(column(name) for name in _PHASE_FIELDS),
    )
    seismogram_parameters = table(
        "aimbatseismogramparameters",
        column("phase_id"),
        column("seismogram_id"),
        *(column(name) for name in _SEISMOGRAM_FIELDS),
    )
    pick = table(
        "aimbatpick", column("seismogram_id"), column("phase_name"), column("time")
    )

    phase_query = select(phase_parameters)
    member_query = (
        select(
            seismogram_parameters.c.phase_id,
            seismogram_parameters.c.seismogram_id,
            *(seismogram_parameters.c[name] for name in _SEISMOGRAM_FIELDS),
            pick.c.time.label(_INITIAL_PICK),
        )
        .join(phase, phase.c.id == seismogram_parameters.c.phase_id)
        .outerjoin(
            pick,
            and_(
                pick.c.seismogram_id == seismogram_parameters.c.seismogram_id,
                pick.c.phase_name == phase.c.name,
            ),
        )
    )
    hexes = _scope_hexes(phases)
    if hexes is not None:
        phase_query = phase_query.where(phase_parameters.c.phase_id.in_(hexes))
        member_query = member_query.where(seismogram_parameters.c.phase_id.in_(hexes))

    members: dict[str, dict[str, Mapping[str, Any]]] = {}
    for row in session.connection().execute(member_query).mappings():
        members.setdefault(row["phase_id"], {})[row["seismogram_id"]] = {
            name: row[name] for name in [*_SEISMOGRAM_FIELDS, _INITIAL_PICK]
        }

    inputs: dict[uuid.UUID, PhaseInputs] = {}
    for row in session.connection().execute(phase_query).mappings():
        stored_id = row["phase_id"]
        inputs[uuid.UUID(hex=stored_id)] = PhaseInputs(
            phase_id=stored_id,
            parameters={name: row[name] for name in _PHASE_FIELDS},
            members=members.get(stored_id, {}),
        )
    return inputs


def compute_digests(
    session: Session, phases: PhaseScope = None
) -> dict[uuid.UUID, PhaseDigests]:
    """Compute the digests of one phase, several, or every phase, in one pass.

    Args:
        session: Database session.
        phases: Phases to compute. All phases if `None`.

    Returns:
        The digests of each phase, keyed by phase ID.
    """
    return {
        key: PhaseDigests.of(inputs)
        for key, inputs in read_inputs(session, phases).items()
    }


def encode_members(members: Collection[uuid.UUID]) -> list[str]:
    """The stored form of an MCCC run's members: hex seismogram IDs, sorted, no duplicates."""
    return sorted({member.hex for member in members})


def _read_fingerprints(
    session: Session, phases: PhaseScope
) -> tuple[
    dict[tuple[uuid.UUID, uuid.UUID], str | None],
    dict[uuid.UUID, tuple[str | None, Any]],
]:
    """Read the stored fingerprints of one phase, several, or every phase.

    Returns:
        The `iccs_fingerprint` of each member's quality, keyed by phase and
        seismogram ID, and the `mccc_fingerprint` and `mccc_members` of each
        phase's quality.
    """
    # `session.connection().execute` does not autoflush.
    session.flush()
    seismogram_parameters = table(
        "aimbatseismogramparameters",
        column("id"),
        column("phase_id"),
        column("seismogram_id"),
    )
    seismogram_quality = table(
        "aimbatseismogramquality",
        column("seismogram_parameters_id"),
        column("iccs_fingerprint"),
    )
    phase_quality = table(
        "aimbatphasequality",
        column("phase_id"),
        column("mccc_fingerprint"),
        column("mccc_members"),
    )
    iccs_query = select(
        seismogram_parameters.c.phase_id,
        seismogram_parameters.c.seismogram_id,
        seismogram_quality.c.iccs_fingerprint,
    ).join(
        seismogram_parameters,
        seismogram_parameters.c.id == seismogram_quality.c.seismogram_parameters_id,
    )
    mccc_query = select(phase_quality)
    hexes = _scope_hexes(phases)
    if hexes is not None:
        iccs_query = iccs_query.where(seismogram_parameters.c.phase_id.in_(hexes))
        mccc_query = mccc_query.where(phase_quality.c.phase_id.in_(hexes))
    iccs = {
        (uuid.UUID(hex=stored_phase), uuid.UUID(hex=seismogram_id)): fingerprint
        for stored_phase, seismogram_id, fingerprint in session.connection().execute(
            iccs_query
        )
    }
    mccc = {
        uuid.UUID(hex=stored_id): (
            fingerprint,
            None if members is None else json.loads(members),
        )
        for stored_id, fingerprint, members in session.connection().execute(mccc_query)
    }
    return iccs, mccc


def iccs_cc_current(session: Session, digests: PhaseDigests) -> bool:
    """Whether every member with an initial pick has a valid stored `iccs_cc`.

    Args:
        session: Database session.
        digests: Current digests of the phase.
    """
    phase_id = uuid.UUID(hex=digests.inputs.phase_id)
    stored, _ = _read_fingerprints(session, phase_id)
    return all(
        stored.get((phase_id, seismogram_id)) == digest
        for seismogram_id, digest in digests.seismogram_cc.items()
    )


class Validity:
    """Whether stored quality values match the current parameters.

    Built once per command, then passed to every reader of quality values. A
    stored value counts only if this says it is valid.
    """

    def __init__(
        self,
        digests: Mapping[uuid.UUID, PhaseDigests],
        iccs_fingerprints: Mapping[tuple[uuid.UUID, uuid.UUID], str | None],
        mccc_stamps: Mapping[uuid.UUID, tuple[str | None, Collection[str] | None]],
    ) -> None:
        """Initialise from current digests and stored fingerprints.

        Args:
            digests: Digests of every phase that will be asked about.
            iccs_fingerprints: Stored `iccs_fingerprint` by phase and seismogram ID.
            mccc_stamps: Stored `mccc_fingerprint` and `mccc_members` by phase ID.
        """
        self._digests = dict(digests)
        self._mccc: dict[uuid.UUID, bool] = {}
        self._iccs: dict[tuple[uuid.UUID, uuid.UUID], bool] = {}
        self._mccc_members: dict[uuid.UUID, frozenset[str]] = {}
        for phase_id, phase in digests.items():
            for seismogram_id in phase.inputs.members:
                key = (phase_id, uuid.UUID(hex=seismogram_id))
                digest = phase.seismogram_cc.get(key[1])
                stored = iccs_fingerprints.get(key)
                self._iccs[key] = digest is not None and stored == digest
            fingerprint, members = mccc_stamps.get(phase_id, (None, None))
            self._mccc[phase_id] = (
                fingerprint is not None
                and members is not None
                and fingerprint
                == phase.mccc([uuid.UUID(hex=member) for member in members])
            )
            self._mccc_members[phase_id] = (
                frozenset(members) if self._mccc[phase_id] and members else frozenset()
            )

    @classmethod
    def read(cls, session: Session, phases: PhaseScope = None) -> Self:
        """Compare the stored fingerprints of one phase, several, or every phase.

        Pending changes in the session are flushed first.

        Args:
            session: Database session.
            phases: Phases to cover. All phases if `None`.
        """
        digests = compute_digests(session, phases)
        return cls(digests, *_read_fingerprints(session, phases))

    def digests(self, phase_id: uuid.UUID) -> PhaseDigests:
        """The current digests of a phase.

        Raises:
            KeyError: If the phase is not covered.
        """
        return self._digests[phase_id]

    def iccs_cc(self, phase_id: uuid.UUID, seismogram_id: uuid.UUID) -> bool:
        """Whether a member's stored `iccs_cc` is valid.

        A member without an initial pick is not processed, so its value is
        never valid.

        Raises:
            KeyError: If the seismogram is not a member of a covered phase.
        """
        return self._iccs[(phase_id, seismogram_id)]

    def mccc(self, phase_id: uuid.UUID) -> bool:
        """Whether a phase's stored MCCC results are valid.

        Raises:
            KeyError: If the phase is not covered.
        """
        return self._mccc[phase_id]

    def mccc_member(self, phase_id: uuid.UUID, seismogram_id: uuid.UUID) -> bool:
        """Whether a member's stored MCCC results are valid.

        They are valid while the phase's MCCC results are, and the member took
        part in that run.

        Raises:
            KeyError: If the seismogram is not a member of a covered phase.
        """
        if (phase_id, seismogram_id) not in self._iccs:
            raise KeyError((phase_id, seismogram_id))
        return seismogram_id.hex in self._mccc_members[phase_id]
