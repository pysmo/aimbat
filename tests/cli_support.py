"""Shared helpers for reading command output and placing log files."""

import os
from pathlib import Path

LOG_DIR = Path(__file__).parent / ".logs"
"""Gitignored directory for the log files of a test session."""

# Rich draws panel borders with one of these, depending on the terminal:
# rounded or square on a Unicode console, ASCII on a legacy encoding.
_VERTICAL = "│┃║|"
_CORNERS = "╭╮╰╯┌┐└┘┏┓┗┛╔╗╚╝+"
_HORIZONTAL = "─━═-"


def error_text(captured: str) -> str:
    """Return printed text with panel borders removed and whitespace collapsed.

    Line endings, wrapping and the box style differ between platforms. The
    result is one line, with words separated by single spaces, so a test can
    check for a phrase with `in`.
    """
    words: list[str] = []
    for line in captured.splitlines():
        line = line.strip()
        if line[:1] in _CORNERS and line[1:2] in _HORIZONTAL:
            # A top or bottom border, possibly with a title.
            line = line.strip(_CORNERS + _HORIZONTAL + " ")
        else:
            if line[:1] in _VERTICAL:
                line = line[1:]
            if line[-1:] in _VERTICAL:
                line = line[:-1]
        words += line.split()
    return " ".join(words)


def worker_logfile() -> str:
    """Return a log file path in `LOG_DIR`, unique per xdist worker.

    Under `pytest-xdist` every worker runs in its own process but shares the
    working directory, so a fixed name would have all workers appending to
    one file. `PYTEST_XDIST_WORKER` is unset on a non-parallel run
    (`"master"`).
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER", "master")
    LOG_DIR.mkdir(exist_ok=True)
    return str(LOG_DIR / f"aimbat_test_{worker}.log")
