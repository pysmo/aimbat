"""MCCC on a phase in aimbat.core."""

import pytest
from pandas import Timedelta, Timestamp
from sqlmodel import Session, select

from pysmo.tools.iccs import ICCS, McccResult

from aimbat.core import create_iccs_instance, run_mccc
from aimbat.core._validity import Validity
from aimbat.models import AimbatPhase, AimbatPick, AimbatSeismogramParameters


def _member(phase: AimbatPhase, seismogram_id: object) -> AimbatSeismogramParameters:
    return next(
        m for m in phase.seismogram_parameters if m.seismogram_id == seismogram_id
    )


class TestMccc:
    def test_populates_quality(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        bound = create_iccs_instance(loaded_session, loaded_phase)
        run_mccc(loaded_session, loaded_phase, bound.iccs, all_seismograms=False)

        assert loaded_phase.quality is not None
        assert isinstance(loaded_phase.quality.mccc_rmse, Timedelta)
        stamped = [
            m.quality
            for m in loaded_phase.seismogram_parameters
            if m.quality is not None and m.quality.mccc_cc_mean is not None
        ]
        assert stamped
        assert all(q.mccc_error is not None or q.mccc_refused for q in stamped)

    @pytest.mark.parametrize("all_seismograms", [True, False])
    def test_deselected_member_by_all_seismograms(
        self, loaded_session: Session, loaded_phase: AimbatPhase, all_seismograms: bool
    ) -> None:
        deselected = loaded_phase.seismogram_parameters[0]
        deselected.select = False
        loaded_session.commit()

        bound = create_iccs_instance(loaded_session, loaded_phase)
        run_mccc(
            loaded_session, loaded_phase, bound.iccs, all_seismograms=all_seismograms
        )

        assert deselected.quality is not None
        assert (deselected.quality.mccc_cc_mean is not None) is all_seismograms

    def test_member_left_out_of_a_later_run_loses_its_results(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        bound = create_iccs_instance(loaded_session, loaded_phase)
        run_mccc(loaded_session, loaded_phase, bound.iccs, all_seismograms=True)
        left_out = loaded_phase.seismogram_parameters[0]
        assert left_out.quality is not None
        assert left_out.quality.mccc_cc_mean is not None
        loaded_session.delete(
            loaded_session.exec(
                select(AimbatPick).where(
                    AimbatPick.seismogram_id == left_out.seismogram_id,
                    AimbatPick.phase_name == loaded_phase.name,
                )
            ).one()
        )
        loaded_session.flush()

        bound = create_iccs_instance(loaded_session, loaded_phase)
        run_mccc(loaded_session, loaded_phase, bound.iccs, all_seismograms=True)

        validity = Validity.read(loaded_session, loaded_phase.id)
        assert validity.mccc(loaded_phase.id)
        assert not validity.mccc_member(loaded_phase.id, left_out.seismogram_id)
        assert left_out.quality.mccc_cc_mean is None


def _fake_mccc_result(
    indices: list[int],
    cc_means: list[float],
    cc_stds: list[float],
    refused: frozenset[int] = frozenset(),
) -> McccResult:
    """Build an `McccResult` for the given `ICCS.seismograms` indices."""
    n = len(indices)
    return McccResult(
        indices=indices,
        picks=[Timestamp("2010-02-27T06:40:00", tz="UTC")] * n,
        errors=[Timedelta(seconds=0.1)] * n,
        rmse=Timedelta(seconds=0.2),
        cc_means=cc_means,
        cc_stds=cc_stds,
        refused=refused,
    )


def _selected_indices(iccs: ICCS) -> list[int]:
    return [i for i, s in enumerate(iccs.seismograms) if s.select]


class TestWriteMcccQualityGuards:
    """`_write_mccc_quality` attribution, refusal handling and CC clamping."""

    def test_clamps_out_of_range_cc_values(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """CC mean is clamped to [0, 1] and CC std to >= 0 before storage."""
        iccs = create_iccs_instance(loaded_session, loaded_phase).iccs
        indices = _selected_indices(iccs)
        n = len(indices)
        assert n >= 2

        cc_means = [1.5, -0.3] + [0.8] * (n - 2)
        cc_stds = [-0.1] + [0.05] * (n - 1)
        monkeypatch.setattr(
            ICCS,
            "run_mccc",
            lambda self, **kw: _fake_mccc_result(indices, cc_means, cc_stds),
        )
        run_mccc(loaded_session, loaded_phase, iccs, all_seismograms=False)

        stored = [
            m.quality
            for m in loaded_phase.seismogram_parameters
            if m.quality is not None and m.quality.mccc_cc_mean is not None
        ]
        assert stored
        for sq in stored:
            assert sq.mccc_cc_mean is not None and 0.0 <= sq.mccc_cc_mean <= 1.0
            assert sq.mccc_cc_std is not None and sq.mccc_cc_std >= 0.0

    def test_metrics_follow_result_indices(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Metrics go to `ICCS.seismograms[indices[i]]`, not to position `i`."""
        iccs = create_iccs_instance(loaded_session, loaded_phase).iccs
        indices = _selected_indices(iccs)[::-1]
        n = len(indices)
        cc_means = [round(0.5 + i / (2 * n), 3) for i in range(n)]
        monkeypatch.setattr(
            ICCS,
            "run_mccc",
            lambda self, **kw: _fake_mccc_result(indices, cc_means, [0.05] * n),
        )
        run_mccc(loaded_session, loaded_phase, iccs, all_seismograms=False)

        for index, cc_mean in zip(indices, cc_means, strict=True):
            sq = _member(loaded_phase, iccs.seismograms[index].extra["id"]).quality
            assert sq is not None
            assert sq.mccc_cc_mean == pytest.approx(cc_mean)

    def test_refused_seismogram_has_no_error(
        self,
        loaded_session: Session,
        loaded_phase: AimbatPhase,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A refused pick stores no error, but keeps its CC metrics."""
        iccs = create_iccs_instance(loaded_session, loaded_phase).iccs
        indices = _selected_indices(iccs)
        n = len(indices)
        refused = indices[0]
        monkeypatch.setattr(
            ICCS,
            "run_mccc",
            lambda self, **kw: _fake_mccc_result(
                indices, [0.8] * n, [0.05] * n, frozenset({refused})
            ),
        )
        run_mccc(loaded_session, loaded_phase, iccs, all_seismograms=False)

        for index in indices:
            sq = _member(loaded_phase, iccs.seismograms[index].extra["id"]).quality
            assert sq is not None
            assert sq.mccc_cc_mean == pytest.approx(0.8)
            if index == refused:
                assert sq.mccc_error is None
            else:
                assert sq.mccc_error == Timedelta(seconds=0.1)
