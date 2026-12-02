"""Actions that align the members of a phase with ICCS or MCCC.

AIMBAT keeps the ICCS instance of the most recently used phase in memory and
reuses it while the phase's parameters are unchanged, so repeated calls do not
rebuild it.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine

from pysmo.tools.iccs import IccsResult, McccResult

from aimbat import core
from aimbat.core import BoundICCS, RunSummary

from ._session import discard_cached_iccs_on_failure, open_session

__all__ = [
    "AlignRun",
    "discard_cached_iccs_on_failure",
    "prepare_iccs",
    "run_iccs",
    "run_mccc",
]


@dataclass(frozen=True)
class AlignRun[R: (IccsResult, McccResult)]:
    """Result of an ICCS or MCCC run, with a summary for display."""

    result: R
    """Result returned by pysmo."""

    summary: RunSummary
    """Description of the outcome of the run."""


def prepare_iccs(phase_id: UUID, *, engine: Engine | None = None) -> BoundICCS:
    """Return an up-to-date ICCS instance for a phase, building one if needed.

    Building an instance computes and stores the CC value of each member with
    the stack. The same instance is returned to later calls while the phase's
    parameters are unchanged, so changes made to it are seen by every caller.
    Code that changes the instance and then stores the changes belongs in
    `discard_cached_iccs_on_failure`, so a failure in between does not leave
    the changed instance in use.

    Args:
        phase_id: ID of the phase.
        engine: Engine to use. Defaults to the project engine.

    Returns:
        The ICCS instance, bound to its phase.

    Raises:
        NoResultFound: If the phase does not exist.
        NoSeismogramsError: If no member of the phase has an initial pick.
    """
    with discard_cached_iccs_on_failure(phase_id), open_session(engine) as session:
        phase = core.get_phase(session, phase_id)
        bound = core.create_iccs_instance(session, phase)
        session.commit()
    return bound


def run_iccs(
    phase_id: UUID,
    *,
    autoflip: bool = False,
    autoselect: bool = False,
    engine: Engine | None = None,
) -> AlignRun[IccsResult]:
    """Align the members of a phase with ICCS and store the refined picks.

    Args:
        phase_id: ID of the phase.
        autoflip: If True, flip members whose CC with the stack is negative.
        autoselect: If True, deselect members whose CC falls below `min_cc`,
            and select them again once it exceeds `min_cc`.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If the phase does not exist.
        NoSeismogramsError: If no member of the phase has an initial pick.
    """
    with discard_cached_iccs_on_failure(phase_id), open_session(engine) as session:
        phase = core.get_phase(session, phase_id)
        iccs = core.create_iccs_instance(session, phase).iccs
        result = core.run_iccs(session, phase, iccs, autoflip, autoselect)
        session.commit()
        summary = core.summarise_iccs_result(result, len(iccs.seismograms))
    return AlignRun(result=result, summary=summary)


def run_mccc(
    phase_id: UUID,
    *,
    all_seismograms: bool = False,
    engine: Engine | None = None,
) -> AlignRun[McccResult]:
    """Refine the picks of a phase's members with MCCC and store them.

    Args:
        phase_id: ID of the phase.
        all_seismograms: If True, include deselected members.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If the phase does not exist.
        NoSeismogramsError: If no member of the phase has an initial pick.
    """
    with discard_cached_iccs_on_failure(phase_id), open_session(engine) as session:
        phase = core.get_phase(session, phase_id)
        iccs = core.create_iccs_instance(session, phase).iccs
        result = core.run_mccc(session, phase, iccs, all_seismograms)
        session.commit()
    return AlignRun(result=result, summary=core.summarise_mccc_result(result))
