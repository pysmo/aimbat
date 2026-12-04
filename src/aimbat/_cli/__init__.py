"""Cyclopts command groups for the AIMBAT CLI, re-exported for `aimbat.app`."""

from .align import app as align
from .data import app as data
from .db import app as db
from .event import app as event
from .phase import app as phase
from .pick import app as pick
from .plot import app as plot
from .project import app as project
from .seismogram import app as seismogram
from .sensor import app as sensor
from .shell import app as shell
from .snapshot import app as snapshot
from .station import app as station
from .tool import app as tool
from .tui import app as tui
from .utils import app as utils

__all__ = [
    "align",
    "data",
    "db",
    "event",
    "phase",
    "pick",
    "plot",
    "project",
    "seismogram",
    "sensor",
    "shell",
    "snapshot",
    "station",
    "tool",
    "tui",
    "utils",
]
