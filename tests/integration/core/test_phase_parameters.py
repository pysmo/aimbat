"""Phase parameters, the completed flag, and the phase tables."""

import uuid

import pytest
from pandas import Timedelta
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import (
    IccsValidationError,
    add_phase,
    dump_phase_parameter_table,
    dump_phase_quality_table,
    dump_phase_table,
    get_completed_phases,
    get_phases,
    initial_picks,
    phase_name_warning,
    set_phase_parameters,
    toggle_phase_completed,
)
from aimbat.core import _iccs as core_iccs
from aimbat.core._validity import compute_digests
from aimbat.models import AimbatEvent, AimbatPhase, AimbatPhaseQuality
from aimbat.types import PhaseParameter
from aimbat.utils import format_validation_error


class TestSetPhaseParameters:
    def test_sets_each_type(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        set_phase_parameters(
            loaded_session,
            loaded_phase.id,
            {
                PhaseParameter.WINDOW_POST: Timedelta(seconds=20),
                PhaseParameter.MIN_CC: 0.75,
                PhaseParameter.BANDPASS_APPLY: False,
            },
        )
        assert loaded_phase.parameters.window_post == Timedelta(seconds=20)
        assert loaded_phase.parameters.min_cc == 0.75
        assert loaded_phase.parameters.bandpass_apply is False

    def test_validate_iccs_refuses_and_changes_nothing(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        window_post = Timedelta(seconds=1.5)
        set_phase_parameters(
            loaded_session,
            loaded_phase.id,
            {PhaseParameter.WINDOW_POST: window_post},
            validate_iccs=True,
        )
        with pytest.raises(IccsValidationError):
            set_phase_parameters(
                loaded_session,
                loaded_phase.id,
                {PhaseParameter.WINDOW_POST: Timedelta(seconds=10000)},
                validate_iccs=True,
            )
        assert loaded_phase.parameters.window_post == window_post

    def test_validate_iccs_passes_on_the_message_of_pysmo(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        """A bandpass above the Nyquist frequency is refused in pysmo's words."""
        max_delta = max(m.seismogram.delta for m in loaded_phase.seismogram_parameters)
        nyquist = 0.5 / max_delta.total_seconds()
        set_phase_parameters(
            loaded_session,
            loaded_phase.id,
            {PhaseParameter.BANDPASS_APPLY: False},
            validate_iccs=True,
        )
        with pytest.raises(IccsValidationError) as excinfo:
            set_phase_parameters(
                loaded_session,
                loaded_phase.id,
                {
                    PhaseParameter.BANDPASS_FMAX: nyquist + 1,
                    PhaseParameter.BANDPASS_APPLY: True,
                },
                validate_iccs=True,
            )
        assert str(excinfo.value) == (
            f"bandpass_fmax must be below the Nyquist frequency ({nyquist} Hz)."
        )
        assert loaded_phase.parameters.bandpass_apply is False

    def test_validate_iccs_passes_without_a_picked_member(
        self, loaded_session: Session
    ) -> None:
        """A phase with nothing to align still takes new parameters."""
        event_id = loaded_session.exec(select(AimbatEvent.id)).first()
        assert event_id is not None
        phase = add_phase(loaded_session, event_id, "S", "Z")
        assert not initial_picks(loaded_session, phase)
        set_phase_parameters(
            loaded_session,
            phase.id,
            {PhaseParameter.MIN_CC: 0.6},
            validate_iccs=True,
        )
        assert phase.parameters.min_cc == 0.6

    def test_validate_iccs_does_not_relabel_a_bug(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failure that is not about the parameters propagates as it is."""

        def _boom(*args: object, **kwargs: object) -> None:
            raise TypeError("not a parameter problem")

        monkeypatch.setattr(core_iccs, "_build_iccs", _boom)
        with pytest.raises(TypeError, match="not a parameter problem"):
            set_phase_parameters(
                loaded_session,
                loaded_phase.id,
                {PhaseParameter.WINDOW_POST: Timedelta(seconds=2)},
                validate_iccs=True,
            )

    @pytest.mark.parametrize("commit", [False, True])
    def test_change_is_kept_only_if_the_caller_commits(
        self, loaded_engine: Engine, commit: bool
    ) -> None:
        with Session(loaded_engine) as session:
            event_id = session.exec(select(AimbatEvent.id)).first()
            assert event_id is not None
            phase = add_phase(session, event_id, "P", "Z")
            session.commit()
            phase_id, before = phase.id, phase.parameters.window_post
            set_phase_parameters(
                session, phase_id, {PhaseParameter.WINDOW_POST: Timedelta(seconds=20)}
            )
            if commit:
                session.commit()

        with Session(loaded_engine) as session:
            stored = session.get_one(AimbatPhase, phase_id).parameters.window_post
            assert stored == (Timedelta(seconds=20) if commit else before)

    def test_rejected_bandpass_bound_names_the_order_that_works(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        """One bound at a time, moving the band up works only fmax first."""
        set_phase_parameters(
            loaded_session,
            loaded_phase.id,
            {PhaseParameter.BANDPASS_FMIN: 0.5, PhaseParameter.BANDPASS_FMAX: 1.0},
        )
        with pytest.raises(ValidationError) as excinfo:
            set_phase_parameters(
                loaded_session, loaded_phase.id, {PhaseParameter.BANDPASS_FMIN: 1.5}
            )
        message = format_validation_error(excinfo.value)
        assert "bandpass_fmax (1 Hz)" in message
        assert "bandpass_fmin (1.5 Hz)" in message
        assert "raise bandpass_fmax before bandpass_fmin" in message

        set_phase_parameters(
            loaded_session, loaded_phase.id, {PhaseParameter.BANDPASS_FMAX: 2.0}
        )
        set_phase_parameters(
            loaded_session, loaded_phase.id, {PhaseParameter.BANDPASS_FMIN: 1.5}
        )
        assert loaded_phase.parameters.bandpass_fmin == 1.5

    def test_batch_crosses_the_fmax_over_fmin_boundary(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        """A batch is validated against the merged state."""
        set_phase_parameters(
            loaded_session,
            loaded_phase.id,
            {PhaseParameter.BANDPASS_FMIN: 0.5, PhaseParameter.BANDPASS_FMAX: 2.0},
        )
        set_phase_parameters(
            loaded_session,
            loaded_phase.id,
            {PhaseParameter.BANDPASS_FMIN: 5.0, PhaseParameter.BANDPASS_FMAX: 10.0},
        )
        assert loaded_phase.parameters.bandpass_fmin == 5.0
        assert loaded_phase.parameters.bandpass_fmax == 10.0

    def test_empty_mapping_is_a_noop(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        before = compute_digests(loaded_session, loaded_phase.id)[
            loaded_phase.id
        ].tracked
        set_phase_parameters(loaded_session, loaded_phase.id, {})
        assert (
            compute_digests(loaded_session, loaded_phase.id)[loaded_phase.id].tracked
            == before
        )

    def test_unknown_phase_raises_even_with_empty_mapping(
        self, loaded_session: Session
    ) -> None:
        with pytest.raises(NoResultFound):
            set_phase_parameters(loaded_session, uuid.uuid4(), {})


class TestToggleCompleted:
    def test_toggles(self, loaded_session: Session, loaded_phase: AimbatPhase) -> None:
        assert toggle_phase_completed(loaded_session, loaded_phase.id) is True
        assert get_completed_phases(loaded_session) == [loaded_phase]
        assert toggle_phase_completed(loaded_session, loaded_phase.id) is False
        assert not get_completed_phases(loaded_session)

    def test_unknown_phase_raises(self, loaded_session: Session) -> None:
        with pytest.raises(NoResultFound):
            toggle_phase_completed(loaded_session, uuid.uuid4())

    def test_moves_only_tracked_and_keeps_quality(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        """`completed` is not an input to processing, but the TUI repaints for it."""
        rmse = Timedelta(milliseconds=1)
        if loaded_phase.quality is None:
            loaded_phase.quality = AimbatPhaseQuality.model_validate(
                {"phase_id": loaded_phase.id}
            )
        loaded_phase.quality.mccc_rmse = rmse
        loaded_session.flush()
        before = compute_digests(loaded_session, loaded_phase.id)[loaded_phase.id]

        toggle_phase_completed(loaded_session, loaded_phase.id)

        after = compute_digests(loaded_session, loaded_phase.id)[loaded_phase.id]
        assert after.tracked != before.tracked
        assert (after.stack, after.instance) == (before.stack, before.instance)
        assert after.mccc(set()) == before.mccc(set())
        assert loaded_phase.quality.mccc_rmse == rmse


class TestTables:
    def test_get_phases_by_event(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        assert get_phases(loaded_session, loaded_phase.event_id) == [loaded_phase]
        other = loaded_session.exec(
            select(AimbatEvent.id).where(AimbatEvent.id != loaded_phase.event_id)
        ).first()
        assert other is not None
        assert not get_phases(loaded_session, other)

    def test_read_model_counts(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        (row,) = dump_phase_table(loaded_session, from_read_model=True)
        assert row["member_count"] == len(loaded_phase.seismogram_parameters)
        assert row["picked_member_count"] == row["member_count"]
        assert row["snapshot_count"] == 1

    def test_parameter_and_quality_tables(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        (parameters,) = dump_phase_parameter_table(
            loaded_session, phase_id=loaded_phase.id
        )
        assert parameters["min_cc"] == loaded_phase.parameters.min_cc
        (quality,) = dump_phase_quality_table(loaded_session, phase_id=loaded_phase.id)
        assert quality["count"] == len(loaded_phase.seismogram_parameters)
        assert "snapshot_id" not in quality


class TestPhaseNameWarning:
    @pytest.mark.parametrize("name", ["P", "pP", "SKS", "PKiKP", "Pn"])
    def test_standard_name(self, name: str) -> None:
        assert phase_name_warning(name) is None

    def test_non_standard_name(self) -> None:
        assert phase_name_warning("Pfoo") == (
            "Phase name 'Pfoo' is not in the IASPEI standard phase list."
        )

    def test_add_phase_accepts_a_non_standard_name(
        self, loaded_session: Session
    ) -> None:
        event_id = loaded_session.exec(select(AimbatEvent.id)).first()
        assert event_id is not None
        assert add_phase(loaded_session, event_id, "Pfoo", "Z").name == "Pfoo"

    @pytest.mark.parametrize(("name", "warned"), [("Pfoo", True), ("P", False)])
    def test_add_phase_logs_the_warning(
        self,
        loaded_session: Session,
        logged_warnings: list[str],
        name: str,
        warned: bool,
    ) -> None:
        event_id = loaded_session.exec(select(AimbatEvent.id)).first()
        assert event_id is not None
        add_phase(loaded_session, event_id, name, "Z")
        assert (phase_name_warning("Pfoo") in logged_warnings) is warned
