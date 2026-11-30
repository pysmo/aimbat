"""The parameter specs, and the hand-written names that must agree with them."""

from typing import Any

import attrs
import pytest
from sqlmodel import SQLModel

from pysmo.tools.iccs import ICCS, MiniIccsSeismogram

from aimbat.models._parameters import (
    PHASE_PARAMETER_SPECS,
    SEISMOGRAM_PARAMETER_SPECS,
    AimbatPhaseParametersBase,
    AimbatSeismogramParametersBase,
    ParameterSpec,
    Reach,
    _parameter_specs,
)
from aimbat.types import PhaseParameter, SeismogramParameter


class TestSpecs:
    def test_every_phase_parameter_has_a_spec(self) -> None:
        assert set(PHASE_PARAMETER_SPECS) == set(AimbatPhaseParametersBase.model_fields)

    def test_every_seismogram_parameter_has_a_spec(self) -> None:
        assert set(SEISMOGRAM_PARAMETER_SPECS) == set(
            AimbatSeismogramParametersBase.model_fields
        )

    def test_field_without_a_spec_is_rejected(self) -> None:
        class Incomplete(SQLModel):
            new_parameter: float = 0.0

        with pytest.raises(TypeError, match="Incomplete.new_parameter"):
            _parameter_specs(Incomplete)

    @pytest.mark.parametrize("reach", [Reach.PHASE, Reach.CONDITIONAL])
    def test_stack_input_must_name_an_iccs_attribute(self, reach: Reach) -> None:
        with pytest.raises(ValueError, match="iccs_attribute"):
            ParameterSpec(stack=reach)

    @pytest.mark.parametrize(
        "inputs",
        [
            {"stack": Reach.PHASE, "iccs_attribute": "select"},
            {"mccc": Reach.PHASE},
            {"iccs_attribute": "min_cc"},
        ],
        ids=["stack", "mccc", "iccs-attribute"],
    )
    def test_bookkeeping_parameter_cannot_be_an_input(
        self, inputs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match="bookkeeping"):
            ParameterSpec(bookkeeping=True, **inputs)


class TestIccsAttributes:
    """The ICCS calls are built from the specs, so mypy does not see the names."""

    def test_phase_parameters_name_iccs_attributes(self) -> None:
        iccs_fields = {field.name for field in attrs.fields(ICCS)}
        named = {spec.iccs_attribute for spec in PHASE_PARAMETER_SPECS.values()}
        assert named - {None} <= iccs_fields

    def test_seismogram_parameters_name_iccs_seismogram_attributes(self) -> None:
        seismogram_fields = {field.name for field in attrs.fields(MiniIccsSeismogram)}
        named = {spec.iccs_attribute for spec in SEISMOGRAM_PARAMETER_SPECS.values()}
        assert named - {None} <= seismogram_fields


class TestEnumsFollowTheModels:
    def test_phase_parameter_enum(self) -> None:
        assert {str(member) for member in PhaseParameter} == set(
            AimbatPhaseParametersBase.model_fields
        )

    def test_seismogram_parameter_enum(self) -> None:
        assert {str(member) for member in SeismogramParameter} == set(
            AimbatSeismogramParametersBase.model_fields
        )


def test_phase_parameters_have_titles() -> None:
    """Every phase parameter has the title the TUI shows."""
    missing = [
        name
        for name, field_info in AimbatPhaseParametersBase.model_fields.items()
        if not field_info.title
    ]
    assert not missing, f"Fields missing title in AimbatPhaseParametersBase: {missing}"
