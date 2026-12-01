"""Base classes defining AIMBAT alignment quality metrics."""

from sqlalchemy import JSON
from sqlmodel import Field, SQLModel

from aimbat.types import (
    PydanticNonNegativeTimedelta,
    SAPandasTimedelta,
)

__all__ = [
    "AimbatPhaseQualityBase",
    "AimbatSeismogramQualityBase",
]


class AimbatPhaseQualityBase(SQLModel):
    """Quality metrics of a phase.

    Inherited by the live and the snapshot table. Fields are `None` until
    MCCC has run.
    """

    mccc_rmse: PydanticNonNegativeTimedelta | None = Field(
        default=None,
        sa_type=SAPandasTimedelta,
        title="MCCC RMSE",
        description="Root-mean-square error of the MCCC inversion fit across the whole array.",
    )

    mccc_members: list[str] | None = Field(
        default=None,
        sa_type=JSON,
        title="MCCC members",
        description=(
            "IDs (hex) of the seismograms in the MCCC run, sorted and without "
            + "duplicates. `None` when there are no MCCC results."
        ),
    )

    mccc_fingerprint: str | None = Field(
        default=None,
        title="MCCC fingerprint",
        description=(
            "Digest of the parameters the MCCC results of the phase and its "
            + "members were computed from."
        ),
    )


class AimbatSeismogramQualityBase(SQLModel):
    """Quality metrics of one seismogram in one phase.

    Inherited by the live and the snapshot table. Fields are `None` until the
    corresponding algorithm has run for this seismogram. The MCCC values are
    valid while the phase's `mccc_fingerprint` matches and the seismogram is
    one of its `mccc_members`.
    """

    iccs_cc: float | None = Field(
        default=None,
        ge=-1.0,
        le=1.0,
        title="ICCS CC",
        description="Pearson cross-correlation coefficient of this seismogram with the ICCS stack.",
    )

    iccs_fingerprint: str | None = Field(
        default=None,
        title="ICCS fingerprint",
        description="Digest of the parameters `iccs_cc` was computed from.",
    )

    mccc_cc_mean: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        title="MCCC CC mean",
        description="Mean cross-correlation coefficient from the MCCC run (waveform quality).",
    )

    mccc_cc_std: float | None = Field(
        default=None,
        ge=0.0,
        title="MCCC CC std",
        description="Standard deviation of cross-correlation coefficients from the MCCC run (waveform consistency).",
    )

    mccc_error: PydanticNonNegativeTimedelta | None = Field(
        default=None,
        sa_type=SAPandasTimedelta,
        title="MCCC error",
        description=(
            "Timing precision (standard error from covariance matrix) from the "
            + "MCCC run. `None` for a pick MCCC left unrefined."
        ),
    )

    mccc_refused: bool | None = Field(
        default=None,
        title="MCCC refused",
        description=(
            "Whether MCCC left the pick unrefined, because its shift would have "
            + "moved the window outside the data. `None` until MCCC has run."
        ),
    )
