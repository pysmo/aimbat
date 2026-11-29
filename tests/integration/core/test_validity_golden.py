"""Golden values and the database read for the parameter digests.

Quality values are stored with these digests and compared against them
later, so the digest of a given parameter set must not change by accident.
If a golden test fails after a deliberate change to a payload, bump
`ENCODING_VERSION` and update the literals. If it fails after anything else
(a dependency bump, a refactor), the stored form of a parameter has changed.
"""

import hashlib
import uuid

from pandas import Timedelta, Timestamp
from sqlalchemy import Engine
from sqlmodel import Session, select

from aimbat.core import add_phase
from aimbat.core._validity import (
    PhaseDigests,
    PhaseInputs,
    compute_digests,
    read_inputs,
)
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseParameters,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatStation,
)

_EVENT_ID = uuid.UUID("00000000-0000-4000-8000-0000000000e1")
_PHASE_ID = uuid.UUID("00000000-0000-4000-8000-0000000000f1")
_A1 = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
_B2 = uuid.UUID("00000000-0000-4000-8000-0000000000b2")
_C3 = uuid.UUID("00000000-0000-4000-8000-0000000000c3")

# The golden phase as the database stores it. B2 has a refined pick, A1 only
# an initial pick, and C3 no pick and is deselected.
GOLDEN_INPUTS = PhaseInputs(
    phase_id="000000000000400080000000000000f1",
    parameters={
        "bandpass_apply": 1,
        "bandpass_fmax": 2.5,
        "bandpass_fmin": 0.05,
        "completed": 0,
        "corners": 4,
        "mccc_damp": 0.1,
        "mccc_min_cc": 0.3,
        "min_cc": 0.6,
        "ramp_width": 0.125,
        "window_post": 12_250_000_000,
        "window_pre": -7_500_000_000,
    },
    members={
        "000000000000400080000000000000b2": {
            "flip": 0,
            "refined_pick": "2011-03-11 05:58:13.123456",
            "select": 1,
            "initial_pick": "2011-03-11 05:58:12.000000",
        },
        "000000000000400080000000000000a1": {
            "flip": 1,
            "refined_pick": None,
            "select": 1,
            "initial_pick": "2011-03-11 05:59:02.000000",
        },
        "000000000000400080000000000000c3": {
            "flip": 0,
            "refined_pick": None,
            "select": 0,
            "initial_pick": None,
        },
    },
)

GOLDEN_STACK = "76f58412fdbe730f1a4dccd306307199192c2cd87d5e88d7e57bc6ccc719b063"
GOLDEN_SEISMOGRAM_CC = {
    _A1: "a00f25076cdcc77c9e3ebb2b993e1d39d67d1f819f625d106f79571a60c284f6",
    _B2: "cad472f0d500f728bccbc79a89e90eec1ae83cf2064fc39aeefb4563117daf05",
}
GOLDEN_INSTANCE = "1513bb0a18aec593d7b92a9cc687e58c93e44c06859980d7d460e58b7d94dfe7"
GOLDEN_TRACKED = "30ed308d22deef8064d60ea6158ef9056f869a666307bcbb35ab8df88b471c1d"
GOLDEN_MCCC_ALL = "b4403e2886c1a69065af5b4cf5f39adbbd52bec6fbb09157b8b23de43855c801"
"""MCCC digest for a run over all three members."""
GOLDEN_MCCC_SELECTED = (
    "519f32f038b7dc9fcbfdcaad214ce53290fab81a195851d6051dc5807b9809a0"
)
"""MCCC digest for a run over the two selected members."""

# The text the stack digest is the SHA-256 of, so a failure can be traced to
# the value whose stored form changed. The other digests use the same encoding.
GOLDEN_STACK_PAYLOAD = (
    '[2,"stack",{"members":[["000000000000400080000000000000a1",'
    '{"flip":1,"pick":"2011-03-11 05:59:02.000000"}],'
    '["000000000000400080000000000000b2",'
    '{"flip":0,"pick":"2011-03-11 05:58:13.123456"}]],'
    '"parameters":{"bandpass_apply":1,"bandpass_fmax":2.5,"bandpass_fmin":0.05,'
    '"corners":4,"ramp_width":0.125,"window_post":12250000000,'
    '"window_pre":-7500000000},"phase":"000000000000400080000000000000f1"}]'
)


def _store_golden_phase(session: Session) -> None:
    """Store the records that read back as `GOLDEN_INPUTS`."""
    session.add(
        AimbatEvent.model_validate(
            {
                "id": _EVENT_ID,
                "time": Timestamp("2011-03-11T05:46:24Z"),
                "latitude": 38.3,
                "longitude": 142.4,
                "depth": 29.0,
            }
        )
    )
    session.add(
        AimbatPhase.model_validate(
            {"id": _PHASE_ID, "event_id": _EVENT_ID, "name": "P", "component": "Z"}
        )
    )
    session.add(
        AimbatPhaseParameters.model_validate(
            {
                "phase_id": _PHASE_ID,
                "ramp_width": 0.125,
                "window_pre": Timedelta(seconds=-7.5),
                "window_post": Timedelta(seconds=12.25),
                "bandpass_apply": True,
                "bandpass_fmin": 0.05,
                "bandpass_fmax": 2.5,
                "corners": 4,
                "min_cc": 0.6,
                "mccc_damp": 0.1,
                "mccc_min_cc": 0.3,
            }
        )
    )
    for name, seismogram_id, flip, select_, refined, initial in (
        (
            "BBB",
            _B2,
            False,
            True,
            Timestamp("2011-03-11T05:58:13.123456Z"),
            Timestamp("2011-03-11T05:58:12Z"),
        ),
        ("AAA", _A1, True, True, None, Timestamp("2011-03-11T05:59:02Z")),
        ("CCC", _C3, False, False, None, None),
    ):
        station = AimbatStation.model_validate(
            {
                "name": name,
                "network": "NW",
                "location": "00",
                "channel": "BHZ",
                "latitude": 10.0,
                "longitude": 20.0,
                "elevation": 30.0,
            }
        )
        session.add(station)
        session.add(
            AimbatSeismogram.model_validate(
                {
                    "id": seismogram_id,
                    "begin_time": Timestamp("2011-03-11T05:50:00Z"),
                    "delta": Timedelta(seconds=0.05),
                    "event_id": _EVENT_ID,
                    "station_id": station.id,
                }
            )
        )
        if initial is not None:
            session.add(
                AimbatPick.model_validate(
                    {"seismogram_id": seismogram_id, "phase_name": "P", "time": initial}
                )
            )
        session.add(
            AimbatSeismogramParameters.model_validate(
                {
                    "phase_id": _PHASE_ID,
                    "seismogram_id": seismogram_id,
                    "flip": flip,
                    "select": select_,
                    "refined_pick": refined,
                }
            )
        )


class TestGoldenDigests:
    """The digests of a fixed parameter set are pinned."""

    def test_stack_digest_matches_documented_payload(self) -> None:
        """The pinned stack digest is the SHA-256 of the payload written above."""
        digest = hashlib.sha256(GOLDEN_STACK_PAYLOAD.encode()).hexdigest()
        assert digest == GOLDEN_STACK

    def test_digests(self) -> None:
        """The digests of the documented inputs."""
        digests = PhaseDigests.of(GOLDEN_INPUTS)
        assert digests.stack == GOLDEN_STACK
        assert digests.seismogram_cc == GOLDEN_SEISMOGRAM_CC
        assert digests.instance == GOLDEN_INSTANCE
        assert digests.tracked == GOLDEN_TRACKED
        assert digests.mccc({_A1, _B2, _C3}) == GOLDEN_MCCC_ALL
        assert digests.mccc({_A1, _B2}) == GOLDEN_MCCC_SELECTED

    def test_read_returns_stored_form(self, engine: Engine) -> None:
        """The golden phase, stored and read back, gives the documented inputs."""
        with Session(engine) as session:
            _store_golden_phase(session)
            session.commit()
        with Session(engine) as session:
            assert read_inputs(session) == {_PHASE_ID: GOLDEN_INPUTS}


class TestRead:
    """Reading parameters from the database."""

    def test_pending_change_is_read(self, engine: Engine) -> None:
        """A change not yet flushed is part of the digests."""
        with Session(engine) as session:
            _store_golden_phase(session)
            session.flush()
            phase = session.get_one(AimbatPhase, _PHASE_ID)
            before = compute_digests(session, phase.id)[phase.id]
            with session.no_autoflush:
                phase.parameters.corners += 1
                after = compute_digests(session, phase.id)[phase.id]
            assert after.stack != before.stack

    def test_one_phase_matches_all_phases(self, loaded_engine: Engine) -> None:
        """Reading one phase gives the same digests as reading every phase."""
        with Session(loaded_engine) as session:
            for event_id in session.exec(select(AimbatEvent.id)).all():
                add_phase(session, event_id, "P", "Z")
            everything = compute_digests(session)
            assert len(everything) > 1
            for phase_id, digests in everything.items():
                assert compute_digests(session, phase_id) == {phase_id: digests}

    def test_members_belong_to_their_phase(self, loaded_engine: Engine) -> None:
        """Each phase's inputs hold exactly its own members."""
        with Session(loaded_engine) as session:
            for event_id in session.exec(select(AimbatEvent.id)).all():
                add_phase(session, event_id, "P", "Z")
            inputs = read_inputs(session)
            for phase in session.exec(select(AimbatPhase)).all():
                assert set(inputs[phase.id].members) == {
                    member.seismogram_id.hex for member in phase.seismogram_parameters
                }
