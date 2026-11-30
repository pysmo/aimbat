"""Integration tests for aimbat.plot._iccs."""

from collections.abc import Callable
from typing import Any

import pytest
from pandas import Timedelta
from sqlmodel import Session

import aimbat.plot._iccs as plot_iccs
from aimbat.core import clear_iccs_cache, create_iccs_instance, initial_picks
from aimbat.models import AimbatPhase
from aimbat.plot import update_bandpass, update_min_cc, update_pick, update_timewindow
from aimbat.types import PhaseParameter


class TestUpdateReturnsChanges:
    """Tests that the `update_*` tools return the new values and store nothing."""

    def test_min_cc_is_returned_not_stored(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The new threshold is returned and the stored parameter is unchanged."""
        before = loaded_phase.parameters.min_cc
        clear_iccs_cache()
        iccs = create_iccs_instance(loaded_session, loaded_phase).iccs

        # Stands in for the interactive widget, which mutates the instance.
        def _set(iccs_arg: Any, *args: object, **kwargs: object) -> None:
            iccs_arg.min_cc = 0.25

        monkeypatch.setattr(plot_iccs, "_update_min_cc", _set)

        changes = update_min_cc(
            iccs, context=False, all_seismograms=False, causal=False, return_fig=False
        )

        assert changes == {PhaseParameter.MIN_CC: 0.25}
        loaded_session.expire_all()
        assert loaded_phase.parameters.min_cc == before

    @pytest.mark.parametrize(
        ("update", "widget", "values", "kwargs"),
        [
            (
                update_bandpass,
                "_update_bandpass",
                {
                    PhaseParameter.BANDPASS_APPLY: True,
                    PhaseParameter.BANDPASS_FMIN: 0.3,
                    PhaseParameter.BANDPASS_FMAX: 1.7,
                    PhaseParameter.CORNERS: 3,
                },
                {"use_matrix_image": False},
            ),
            (
                update_timewindow,
                "_update_timewindow",
                {
                    PhaseParameter.WINDOW_PRE: Timedelta(seconds=-11),
                    PhaseParameter.WINDOW_POST: Timedelta(seconds=13),
                },
                {"use_matrix_image": False, "causal": False},
            ),
        ],
        ids=["bandpass", "timewindow"],
    )
    def test_phase_parameters_are_returned_not_stored(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
        update: Callable[..., Any],
        widget: str,
        values: dict[PhaseParameter, Any],
        kwargs: dict[str, bool],
    ) -> None:
        """Each value the widget sets is returned under its parameter."""
        before = loaded_phase.parameters.model_dump()
        clear_iccs_cache()
        iccs = create_iccs_instance(loaded_session, loaded_phase).iccs

        def _set(iccs_arg: Any, *args: object, **kwargs: object) -> None:
            for name, value in values.items():
                setattr(iccs_arg, name, value)

        monkeypatch.setattr(plot_iccs, widget, _set)

        changes = update(
            iccs, context=False, all_seismograms=False, return_fig=False, **kwargs
        )

        assert changes == values
        loaded_session.expire_all()
        assert loaded_phase.parameters.model_dump() == before

    def test_picks_are_keyed_by_seismogram_id(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Each seismogram's new pick is returned under its ID."""
        clear_iccs_cache()
        iccs = create_iccs_instance(loaded_session, loaded_phase).iccs
        shift = Timedelta(seconds=1)

        def _shift(iccs_arg: Any, *args: object, **kwargs: object) -> None:
            for seis in iccs_arg.seismograms:
                seis.refined_pick = seis.initial_pick + shift

        monkeypatch.setattr(plot_iccs, "_update_pick", _shift)

        picks = update_pick(
            iccs,
            context=False,
            all_seismograms=False,
            use_matrix_image=False,
            causal=False,
            return_fig=False,
        )

        assert picks == {
            seismogram_id: time + shift
            for seismogram_id, time in initial_picks(
                loaded_session, loaded_phase
            ).items()
        }
