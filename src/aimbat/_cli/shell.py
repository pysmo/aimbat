"""Interactive AIMBAT shell with tab-completion and command history.

All CLI commands are available. Press Tab to complete commands, options
and IDs, Ctrl+D or type `exit` to leave.

Shell-only commands:

- `event switch [ID]` sets the event of the following commands, or clears
  it without an ID.
- `phase switch [NAME [COMPONENT]]` sets the phase of the following
  commands, or clears it without a name.
"""

import uuid
from typing import TYPE_CHECKING, Annotated

from cyclopts import App

from .common import (
    DebugParameter,
    event_parameter,
    handle_issues,
    print_error_panel,
)

if TYPE_CHECKING:
    from rich.console import Console

    from aimbat._cli._shell_completer import ShellCompleter
    from aimbat.core import BoundICCS

app = App(name="shell", help=__doc__, help_format="markdown")

type _CompletionDict = dict[str, "_CompletionDict | None"]


def _build_completion_dict(cyclopts_app: App) -> _CompletionDict:
    """Recursively build a NestedCompleter dict from a cyclopts app tree."""
    skip: set[str] = set(cyclopts_app.help_flags)
    if hasattr(cyclopts_app, "version_flags"):
        skip.update(cyclopts_app.version_flags)
    result: _CompletionDict = {}

    # Flags from this app's own default command.
    if cyclopts_app.default_command is not None:
        for arg in cyclopts_app.assemble_argument_collection():
            if arg.show:
                for flag in arg.names:
                    if flag.startswith("-") and flag not in skip:
                        result[flag] = None

    # Subcommands (recurse).
    for name in cyclopts_app:
        if name in skip:
            continue
        sub = cyclopts_app[name]
        nested = _build_completion_dict(sub)
        result[name] = nested if nested else None
    return result


def _shell_completer(cyclopts_app: App) -> "ShellCompleter":
    """Return the shell's tab completer, with shell-only commands added.

    Commands that make no sense inside the shell (`shell`, `tui` and
    `utils completion`) are left out, and `event switch`, `phase switch` and
    `exit` are added.
    """
    from prompt_toolkit.completion import NestedCompleter

    from aimbat.models import AimbatEvent

    from ._shell_completer import ShellCompleter
    from .common import ProjectValueConverter, UuidConverter

    completion_dict = _build_completion_dict(cyclopts_app)
    completion_dict.pop("shell", None)
    completion_dict.pop("tui", None)
    utils_completions = completion_dict.get("utils")
    if isinstance(utils_completions, dict):
        utils_completions.pop("completion", None)
    for group in ("event", "phase"):
        group_completions = completion_dict.get(group)
        if isinstance(group_completions, dict):
            group_completions["switch"] = None
    completion_dict["exit"] = None

    return ShellCompleter(
        cyclopts_app,
        NestedCompleter.from_nested_dict(completion_dict),
        shell_only={
            ("event", "switch"): (UuidConverter(AimbatEvent),),
            ("phase", "switch"): (
                ProjectValueConverter("phase_names"),
                ProjectValueConverter("phase_components", upper=True),
            ),
        },
    )


_EVENT_FLAGS = ("--event", "--event-id")


def _extract_flag(tokens: list[str], *flags: str) -> str | None:
    """Return the value given to any of `flags` in a token list, or None."""
    for i, tok in enumerate(tokens):
        if tok in flags and i + 1 < len(tokens):
            return tokens[i + 1]
        for flag in flags:
            if tok.startswith(f"{flag}="):
                return tok.split("=", 1)[1]
    return None


def _command_component(tokens: list[str]) -> str | None:
    """Return the `--component` of a command, read as the command reads it."""
    value = _extract_flag(tokens, "--component")
    return None if value is None else value.strip().upper()


def _parse_event_id(value: str) -> uuid.UUID:
    """Parse a full UUID or unique prefix into a UUID.

    Mirrors the --event converter used by CLI commands so that `event switch`
    accepts the same shortened prefixes.
    """
    try:
        return uuid.UUID(value)
    except ValueError:
        from sqlmodel import Session

        from aimbat.db import engine
        from aimbat.models import AimbatEvent
        from aimbat.utils import string_to_uuid

        with Session(engine) as session:
            return string_to_uuid(session, value, AimbatEvent)


_PHASE_SWITCH_USAGE = "phase switch [NAME [COMPONENT]]"


def _parse_phase_switch(arguments: list[str]) -> tuple[str | None, str | None]:
    """Return the phase name and component given to `phase switch`.

    No arguments clear both.

    Raises:
        ValueError: If the arguments are not a name and an optional component,
            or no phase in the project has that name and component.
    """
    if not arguments:
        return None, None
    name, *rest = (argument.strip() for argument in arguments)
    if len(rest) > 1 or not name or any(a.startswith("-") for a in (name, *rest)):
        raise ValueError(f"Usage: {_PHASE_SWITCH_USAGE}")
    component = rest[0].upper() if rest else None

    from sqlmodel import Session, col, select

    from aimbat.db import engine
    from aimbat.models import AimbatPhase

    statement = select(AimbatPhase.id).where(col(AimbatPhase.name) == name)
    if component is not None:
        statement = statement.where(col(AimbatPhase.component) == component)
    with Session(engine) as session:
        if session.exec(statement).first() is None:
            on = f" on {component}" if component is not None else ""
            raise ValueError(f"No phase {name}{on} in the project.")
    return name, component


def _check_iccs(
    console: "Console",
    prev: "BoundICCS | None",
    *,
    startup: bool = False,
    event_id: uuid.UUID | None = None,
    phase: str | None = None,
    component: str | None = None,
) -> "BoundICCS | None":
    """Query ICCS status and print a line only when something changes.

    On startup (`startup=True`) always prints. On subsequent calls prints only
    when status changes: stale cache rebuilt, phase changed, ICCS became
    invalid, or recovered. The phase is selected as a command selects it:
    by `phase` and `component`, else by `DEFAULT_PHASE` and
    `DEFAULT_COMPONENT`, else it is the event's only phase.

    Args:
        console: Rich console for output.
        prev: The BoundICCS from the previous check, or None.
        startup: If True, always print regardless of previous state.
        event_id: Event to check ICCS for.
        phase: Phase name given to the command, if any.
        component: Component given to the command, if any.

    Returns:
        The current BoundICCS, or None if unavailable.
    """
    import os

    from sqlalchemy.exc import NoResultFound

    from aimbat.actions import prepare_iccs

    from .common import resolve_phase_option

    try:
        if event_id is None:
            raise NoResultFound("No event specified.")
        name = phase if phase is not None else os.environ.get("DEFAULT_PHASE")
        phase_id = resolve_phase_option(event_id, name, component)
        bound = prepare_iccs(phase_id)
        changed = prev is None or prev.phase_id != bound.phase_id or bound is not prev
        if startup or changed:
            console.print(
                f"[green]ICCS ready[/green] (phase {str(bound.phase_id)[:8]})"
            )
        return bound
    except Exception as exc:
        if startup or prev is not None:
            # startup: always report; post-command: only report on transition
            console.print(f"[yellow]ICCS not ready[/yellow]: {exc}")
        return None


@app.default
@handle_issues
def cli_shell(
    event_id: Annotated[
        uuid.UUID | None,
        event_parameter(
            help=(
                "Start the shell in the context of a specific event. Full UUID or any"
                + " unique prefix as shown in the table. "
            )
        ),
    ] = None,
    *,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Start an interactive AIMBAT shell."""
    import os
    import shlex
    from pathlib import Path

    from cyclopts import CycloptsError
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
    from rich.console import Console

    from aimbat.app import app as aimbat_app

    console = Console()

    # Shell-local event context, None if no event specified.
    # Modified by `event switch`.
    shell_event_id: uuid.UUID | None = event_id

    # The shell's event and phase reach commands through the variables they
    # fall back on. Explicit options always take precedence. The values from
    # before the shell started are restored when it exits.
    context_variables = ("DEFAULT_EVENT_ID", "DEFAULT_PHASE", "DEFAULT_COMPONENT")
    saved_environment = {name: os.environ.get(name) for name in context_variables}

    def _set_variable(name: str, value: str | None) -> None:
        if value is not None:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)

    def _set_shell_event(eid: uuid.UUID | None) -> None:
        nonlocal shell_event_id
        shell_event_id = eid
        _set_variable("DEFAULT_EVENT_ID", None if eid is None else str(eid))

    _set_shell_event(shell_event_id)

    import sys

    completer = _shell_completer(aimbat_app)
    pt_session: PromptSession[str] | None = None
    if sys.stdin.isatty():
        pt_session = PromptSession(
            history=FileHistory(str(Path.home() / ".aimbat_history")),
            completer=completer,
            complete_while_typing=True,
        )

    console.print(
        "[bold]AIMBAT shell[/bold]  (Tab to complete, Ctrl+D or "
        + "[bold]exit[/bold] to quit)"
    )

    current_bound = _check_iccs(console, None, startup=True, event_id=shell_event_id)

    def _prompt() -> str:
        context = [] if shell_event_id is None else [str(shell_event_id)[:8]]
        for name in ("DEFAULT_PHASE", "DEFAULT_COMPONENT"):
            if value := os.environ.get(name, "").strip():
                context.append(value)
        return f"aimbat [{' '.join(context)}]> " if context else "aimbat> "

    try:
        while True:
            try:
                if pt_session is not None:
                    text = pt_session.prompt(_prompt).strip()
                else:
                    raw = sys.stdin.readline()
                    if not raw:
                        break
                    text = raw.strip()
            except KeyboardInterrupt:
                continue
            except EOFError:
                break

            if not text:
                continue
            # Commands can add or delete records, so re-read IDs next time.
            completer.invalidate()
            if text in ("exit", "quit", "q"):
                break

            try:
                tokens = shlex.split(text)
            except ValueError as exc:
                console.print(f"[red]Parse error:[/red] {exc}")
                continue

            # Strip a leading "aimbat" token typed out of habit and remind the user.
            if tokens and tokens[0] == "aimbat":
                tokens = tokens[1:]
                console.print("[dim]Tip: no need to type 'aimbat' in the shell.[/dim]")
                if not tokens:
                    continue

            # Shell-only: "event switch [id]" changes context.
            if tokens[:2] == ["event", "switch"]:
                if len(tokens) < 3:
                    # No argument: clear shell event context.
                    _set_shell_event(None)
                    current_bound = _check_iccs(
                        console, None, startup=True, event_id=None
                    )
                else:
                    try:
                        _set_shell_event(_parse_event_id(tokens[2]))
                        current_bound = _check_iccs(
                            console, None, startup=True, event_id=shell_event_id
                        )
                    except Exception as exc:
                        print_error_panel(exc)
                continue

            # Shell-only: "phase switch [name [component]]" changes context.
            if tokens[:2] == ["phase", "switch"]:
                try:
                    name, component = _parse_phase_switch(tokens[2:])
                except Exception as exc:
                    print_error_panel(exc)
                    continue
                _set_variable("DEFAULT_PHASE", name)
                _set_variable("DEFAULT_COMPONENT", component)
                current_bound = _check_iccs(
                    console, None, startup=True, event_id=shell_event_id
                )
                continue

            try:
                aimbat_app(tokens, exit_on_error=False)

                # Check ICCS for the event and phase targeted by the command.
                # If the user passed --event all (or no explicit flag), fall
                # back to the shell context event.
                explicit_flag = _extract_flag(tokens, *_EVENT_FLAGS)
                check_event_id: uuid.UUID | None
                if explicit_flag and explicit_flag.lower() != "all":
                    check_event_id = _parse_event_id(explicit_flag)
                else:
                    check_event_id = shell_event_id
                current_bound = _check_iccs(
                    console,
                    current_bound,
                    event_id=check_event_id,
                    phase=_extract_flag(tokens, "--phase"),
                    component=_command_component(tokens),
                )
            except (CycloptsError, SystemExit):
                # Errors already printed by Cyclopts or subcommand
                pass
            except Exception as exc:
                print_error_panel(exc)
    finally:
        for name, value in saved_environment.items():
            _set_variable(name, value)
