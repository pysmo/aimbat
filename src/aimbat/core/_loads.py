"""Loader options shared by the core modules."""

from typing import Any

from sqlalchemy.orm import selectinload

from aimbat.models import AimbatPhase, AimbatSeismogram, AimbatSeismogramParameters
from aimbat.utils import rel


def phase_loads(*, event: bool = False, waveforms: bool = False) -> tuple[Any, ...]:
    """Loader options for a phase's parameters, quality and members.

    Each member is loaded with its quality. With `event`, the phase's event is
    loaded too. With `waveforms`, each member's seismogram and data source,
    which building an ICCS instance reads.
    """
    member_loads: list[Any] = [selectinload(rel(AimbatSeismogramParameters.quality))]
    if waveforms:
        member_loads.append(
            selectinload(rel(AimbatSeismogramParameters.seismogram)).selectinload(
                rel(AimbatSeismogram.datasource)
            )
        )
    loads: list[Any] = [
        selectinload(rel(AimbatPhase.parameters)),
        selectinload(rel(AimbatPhase.quality)),
        selectinload(rel(AimbatPhase.seismogram_parameters)).options(*member_loads),
    ]
    if event:
        loads.append(selectinload(rel(AimbatPhase.event)))
    return tuple(loads)
