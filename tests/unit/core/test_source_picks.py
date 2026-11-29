"""Which picks of one data source are stored, and when they conflict."""

import pytest
from pandas import Timedelta, Timestamp

from aimbat.core._data import _source_picks
from aimbat.io import SourcePick

T = Timestamp("2020-01-01T00:01:00.000001", tz="UTC")


def test_times_within_a_microsecond_are_one_pick() -> None:
    picks = [
        SourcePick("P", T, "a"),
        SourcePick("P", T + Timedelta(nanoseconds=300), "t0"),
    ]
    assert _source_picks(picks, "x.sac", None) == {"P": T}


def test_times_a_microsecond_apart_conflict() -> None:
    picks = [SourcePick("P", T, "a"), SourcePick("P", T + Timedelta(1, "us"), "t0")]
    with pytest.raises(ValueError, match="two times for phase P"):
        _source_picks(picks, "x.sac", None)


def test_phases_ignore_unnamed_and_other_picks() -> None:
    picks = [SourcePick(None, T, "t1"), SourcePick("S", T, "t2")]
    assert _source_picks(picks, "x.sac", frozenset({"P"})) == {}
