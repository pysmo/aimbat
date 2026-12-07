"""Unit tests for the order of the rows of the Live data table."""

from typing import Any

from aimbat._tui._panels import _cc_order


def test_cc_order() -> None:
    rows: list[dict[str, Any]] = [
        {"Channel": "B", "Stack CC": None},
        {"Channel": "C", "Stack CC": 0.5},
        {"Channel": "A", "Stack CC": float("nan")},
        {"Channel": "D", "Stack CC": 0.9},
        {"Channel": "E", "Stack CC": -0.7},
        {"Channel": "F", "Stack CC": 0.5},
    ]
    assert [r["Channel"] for r in sorted(rows, key=_cc_order)] == [
        "D",
        "C",
        "F",
        "E",
        "A",
        "B",
    ]
