"""Tests for the shared reading of printed panels."""

import io

import pytest
from cli_support import error_text
from rich import box
from rich.console import Console
from rich.panel import Panel

_MESSAGE = "The phase has no members on component Z of this event."


@pytest.mark.parametrize("panel_box", [box.ROUNDED, box.SQUARE, box.ASCII])
def test_panel_reads_as_its_message(panel_box: box.Box) -> None:
    """Borders, the title and wrapping are dropped from a narrow panel."""
    out = io.StringIO()
    Console(file=out, width=30).print(Panel(_MESSAGE, title="Error", box=panel_box))

    assert _MESSAGE in error_text(out.getvalue())


def test_windows_line_endings() -> None:
    assert error_text("first line\r\nsecond  line\r\n") == "first line second line"


def test_text_outside_a_panel_is_kept() -> None:
    assert error_text("| a -b +c |") == "a -b +c"
