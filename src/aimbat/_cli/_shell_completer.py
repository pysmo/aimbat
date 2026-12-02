"""Tab completion for `aimbat shell`, including choices and record IDs."""

import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cyclopts import App, Argument
from prompt_toolkit.completion import (
    CompleteEvent,
    Completer,
    Completion,
    NestedCompleter,
)
from prompt_toolkit.document import Document

from .common import ProjectValueConverter, UuidConverter, describe_records

if TYPE_CHECKING:
    from sqlmodel import Session

    from aimbat.models import AimbatTypes

__all__ = ["ShellCompleter"]

# What an argument's value is completed from: an ID lookup, values read from
# the project, or fixed choices.
type _Values = UuidConverter | ProjectValueConverter | tuple[str, ...]


@dataclass(frozen=True)
class _Context:
    """The values already typed on the line that narrow a project value."""

    event: str | None = None
    seismogram: str | None = None
    phase: str | None = None
    component: str | None = None


@dataclass(frozen=True)
class _IdChoice:
    short: str
    clean: str
    meta: str


@dataclass(frozen=True)
class _Word:
    """The word under the cursor, as typed and as the command will read it."""

    value: str  # Unquoted, without a leading `--option=`.
    length: int  # Characters it spans on the line, quotes included.
    quote: str = ""  # An opening quote not yet closed.
    lead: str = ""  # `--option=` typed before the value.

    def completion(self, candidate: str, meta: str | None = None) -> Completion:
        """Replace the word with `candidate`, closing any open quote."""
        return Completion(
            self.lead + self.quote + candidate + self.quote,
            start_position=-self.length,
            display=candidate,
            display_meta=meta,
        )


class ShellCompleter(Completer):
    """Completes commands and options, and the values of arguments.

    Values are completed for arguments with fixed choices (e.g. a parameter
    name), for arguments that take a record ID, and for arguments that take a
    value from the project (a phase name or a component). Project values are
    narrowed by the event and other values already on the line, or by the
    shell's event context.

    IDs and project values are read from the project database and cached until
    `invalidate` is called, which the shell does after every command. Records
    written elsewhere (the TUI, another process) appear after the next command.
    """

    def __init__(
        self,
        app: App,
        nested: NestedCompleter,
        shell_only: (
            dict[tuple[str, ...], tuple[UuidConverter | ProjectValueConverter, ...]]
            | None
        ) = None,
    ) -> None:
        """Create the completer.

        Args:
            app: The AIMBAT cyclopts app, used to find which arguments take IDs.
            nested: Completer for the subcommands of command groups.
            shell_only: The positional arguments of commands that exist only
                in the shell, in order, keyed by command path (e.g.
                `("event", "switch")`).
        """
        self._app = app
        self._nested = nested
        self._shell_only = shell_only or {}
        self._cache: dict[type, list[_IdChoice]] = {}
        self._value_cache: dict[tuple[str, _Context], list[str]] = {}

    def invalidate(self) -> None:
        """Forget cached IDs and values, so the next completion reads them again."""
        self._cache.clear()
        self._value_cache.clear()

    def get_completions(
        self, document: Document, complete_event: CompleteEvent
    ) -> Iterator[Completion]:
        """Yield completions for the text before the cursor."""
        # Private in cyclopts, but it is the parser the CLI itself uses, so the
        # shell's slots can't drift from the CLI's. Tests cover every use.
        from cyclopts.completion._engine import resolve_slot
        from cyclopts.completion._readline import split_line

        text = document.text_before_cursor
        if (split := split_line(text)) is None:
            return  # e.g. a trailing backslash.
        words, quote = split
        word = _Word(words[-1], len(text) - _word_start(text), quote)

        for path, positionals in self._shell_only.items():
            typed = words[len(path) : -1]
            if tuple(words[: len(path)]) == path and len(words) > len(path):
                if len(typed) < len(positionals) and not word.value.startswith("-"):
                    context = _shell_only_context(positionals, typed)
                    yield from self._value_completions(
                        positionals[len(typed)], word, context
                    )
                return

        # cyclopts' completion engine parses the line as the CLI would, so the
        # argument under the cursor matches what the command will receive.
        slot = resolve_slot(self._app, words)
        if slot is None:
            return
        if slot.command_app.default_command is None:
            # A command group: complete its subcommands, including shell-only ones.
            yield from self._nested.get_completions(document, complete_event)
            return

        word = _Word(slot.incomplete, word.length, quote, slot.prefix)
        typed = slot.unused  # The words after the command.
        after_dash = "--" in typed  # Only positional values follow `--`.
        names = {name for arg in slot.arguments for name in arg.names}
        if not after_dash and typed and typed[-1].startswith("-"):
            if typed[-1] not in names:
                return  # An unknown option might take a value. Don't guess.

        active = slot.active
        if active is not None and not slot.option_name:
            if (values := _values(active)) is not None:
                yield from self._value_completions(
                    values, word, _context(slot.arguments)
                )
            if slot.prefix or (typed and typed[-1] in active.names):
                return  # The word is an option's value, so no options follow.
        if after_dash or (slot.incomplete and not slot.incomplete.startswith("-")):
            return
        hidden = set(slot.command_app.help_flags) | set(slot.command_app.version_flags)
        for arg in slot.arguments:
            if not arg.show or arg.tokens:
                continue
            for name in arg.names:
                if name.startswith("-") and name not in hidden:
                    if name.startswith(slot.incomplete):
                        yield word.completion(name)

    def _value_completions(
        self, values: _Values, word: _Word, context: _Context = _Context()
    ) -> Iterator[Completion]:
        if isinstance(values, tuple):
            for name in values:
                if name.startswith(word.value):
                    yield word.completion(name)
            return
        if isinstance(values, ProjectValueConverter):
            typed = word.value.upper() if values.upper else word.value
            for value in self._project_values(values.source, context):
                if value.startswith(typed):
                    yield word.completion(value)
            return
        converter = values
        typed = word.value.replace("-", "").lower()
        if converter.allow_all and "all".startswith(word.value.lower()):
            yield word.completion("all")
        for choice in self._choices(converter.model_class):
            if choice.clean.startswith(typed):
                yield word.completion(choice.short, choice.meta)

    def _choices(self, model_class: "type[AimbatTypes]") -> list[_IdChoice]:
        if model_class not in self._cache:
            try:
                self._cache[model_class] = _read_choices(model_class)
            except Exception as exc:
                # No project, or one the shell can't read: offer no IDs rather
                # than break the prompt. Cached, so it is logged once per command.
                from aimbat.logger import logger

                logger.debug(f"No {model_class.__name__} IDs to complete: {exc}")
                self._cache[model_class] = []
        return self._cache[model_class]

    def _project_values(self, source: str, context: _Context) -> list[str]:
        key = (source, context)
        if key not in self._value_cache:
            try:
                self._value_cache[key] = _read_values(source, context)
            except Exception as exc:
                # As for IDs: no values rather than a broken prompt.
                from aimbat.logger import logger

                logger.debug(f"No {source} to complete: {exc}")
                self._value_cache[key] = []
        return self._value_cache[key]


def _word_start(text: str) -> int:
    """Return where the last word of `text` starts, counting its quotes."""
    start, quote, escaped = 0, "", False
    for i, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char.isspace():
            start = i + 1
    return start


def _values(arg: Argument) -> _Values | None:
    """Return what `arg`'s value is completed from, if anything."""
    converter = arg.parameter.converter
    if isinstance(converter, UuidConverter | ProjectValueConverter):
        return converter
    # `force`: choices hidden from help (`show_choices=False`) still complete.
    return arg.get_choices(force=True) or None


def _read_choices(model_class: "type[AimbatTypes]") -> list[_IdChoice]:
    """Read the IDs of `model_class` records, shortened as in AIMBAT's tables."""
    from sqlmodel import Session

    from aimbat.db import engine

    with Session(engine) as session:
        return [
            _IdChoice(short, str(record_id).replace("-", ""), meta)
            for record_id, short, meta in describe_records(
                session, model_class, event_id=_shell_event_id()
            )
        ]


def _context(arguments: Iterable[Argument]) -> _Context:
    """Return the event, seismogram, phase and component typed on the line."""
    from aimbat.models import AimbatEvent, AimbatSeismogram

    found: dict[str, str] = {}
    for arg in arguments:
        if not arg.tokens:
            continue
        value = arg.tokens[-1].value
        converter = arg.parameter.converter
        if isinstance(converter, UuidConverter):
            if converter.model_class is AimbatEvent:
                found["event"] = value
            elif converter.model_class is AimbatSeismogram:
                found["seismogram"] = value
        elif isinstance(converter, ProjectValueConverter):
            if converter.source in ("phase_names", "seismogram_phases"):
                found["phase"] = value
            elif converter.source == "phase_components":
                found["component"] = value.upper()
    return _Context(**found)


def _shell_only_context(
    positionals: Iterable[UuidConverter | ProjectValueConverter], typed: list[str]
) -> _Context:
    """Return the phase and component typed for a shell-only command."""
    found: dict[str, str] = {}
    for converter, value in zip(positionals, typed, strict=False):
        if isinstance(converter, ProjectValueConverter):
            if converter.source == "phase_names":
                found["phase"] = value
            elif converter.source == "phase_components":
                found["component"] = value.upper()
    return _Context(**found)


def _read_values(source: str, context: _Context) -> list[str]:
    """Read the project values of `source`, narrowed by `context`."""
    from sqlmodel import Session, col, select

    from aimbat.db import engine
    from aimbat.models import (
        AimbatEvent,
        AimbatPhase,
        AimbatPick,
        AimbatSeismogram,
        AimbatStation,
    )

    with Session(engine) as session:
        event_id = _typed_id(session, context.event, AimbatEvent) or _shell_event_id()
        component = context.component
        if source == "seismogram_phases":
            seismogram_id = _typed_id(session, context.seismogram, AimbatSeismogram)
            if seismogram_id is not None:
                seismogram = session.get_one(AimbatSeismogram, seismogram_id)
                event_id = seismogram.event_id
                component = seismogram.station.component

        if source in ("phase_names", "seismogram_phases", "phase_components"):
            statement = select(AimbatPhase)
            if event_id is not None:
                statement = statement.where(col(AimbatPhase.event_id) == event_id)
            phases = session.exec(statement).all()
            if source == "phase_components":
                return sorted(
                    {
                        p.component
                        for p in phases
                        if context.phase is None or p.name == context.phase
                    }
                )
            return sorted(
                {
                    p.name
                    for p in phases
                    if component is None or p.component == component
                }
            )

        if source == "pick_names":
            picks = select(AimbatPick.phase_name).join(AimbatSeismogram)
            if event_id is not None:
                picks = picks.where(col(AimbatSeismogram.event_id) == event_id)
            return sorted(set(session.exec(picks).all()))

        if source == "seismogram_components":
            channels = select(AimbatStation.channel).join(AimbatSeismogram)
            if event_id is not None:
                channels = channels.where(col(AimbatSeismogram.event_id) == event_id)
            return sorted({channel[-1] for channel in session.exec(channels).all()})

    raise ValueError(f"Unknown source of values: {source}.")


def _typed_id(
    session: "Session", typed: str | None, model_class: "type[AimbatTypes]"
) -> uuid.UUID | None:
    """Resolve an ID or prefix typed on the line, or `None` if it resolves to none."""
    if typed is None:
        return None
    from aimbat.utils import string_to_uuid

    try:
        return string_to_uuid(session, typed, model_class)
    except ValueError:
        return None


def _shell_event_id() -> uuid.UUID | None:
    """Return the shell's event context (see `event switch`), if one is set."""
    import os

    try:
        return uuid.UUID(os.environ.get("DEFAULT_EVENT_ID", ""))
    except ValueError:
        return None
