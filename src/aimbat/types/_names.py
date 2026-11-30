"""Pydantic annotations for phase names, channel codes and components."""

import re
from typing import Annotated

from pydantic import AfterValidator

__all__ = [
    "MAX_PHASE_NAME_LENGTH",
    "PydanticChannelCode",
    "PydanticComponent",
    "PydanticPhaseName",
]

MAX_PHASE_NAME_LENGTH = 32
"""Longest phase name allowed, in characters."""

_BLANK_OR_CONTROL = re.compile(r"[\s\x00-\x1f\x7f]")


def _is_code(value: str, length: int) -> bool:
    return (
        len(value) == length
        and value.isascii()
        and value.isalnum()
        and value == value.upper()
    )


def _validate_phase_name(name: str) -> str:
    if not name:
        raise ValueError("A phase name must not be empty.")
    if _BLANK_OR_CONTROL.search(name):
        raise ValueError(
            f"Phase name {name!r} contains whitespace or control characters."
        )
    if len(name) > MAX_PHASE_NAME_LENGTH:
        raise ValueError(
            f"Phase name {name!r} is longer than {MAX_PHASE_NAME_LENGTH} characters."
        )
    return name


def _validate_channel_code(channel: str) -> str:
    if not _is_code(channel, 3):
        raise ValueError(
            f"Channel code {channel!r} is not three upper-case letters or digits."
        )
    return channel


def _validate_component(component: str) -> str:
    if not _is_code(component, 1):
        raise ValueError(
            f"Component {component!r} is not one upper-case letter or digit."
        )
    return component


type PydanticPhaseName = Annotated[str, AfterValidator(_validate_phase_name)]
"""A phase name: not empty, no whitespace or control characters, at most
`MAX_PHASE_NAME_LENGTH` characters. Membership of a standard list of phase
names is not checked."""

type PydanticChannelCode = Annotated[str, AfterValidator(_validate_channel_code)]
"""A channel code: three upper-case ASCII letters or digits. The last is the
component."""

type PydanticComponent = Annotated[str, AfterValidator(_validate_component)]
"""The component of a channel code: one upper-case ASCII letter or digit."""
