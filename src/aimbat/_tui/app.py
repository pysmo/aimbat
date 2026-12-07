"""AIMBAT Terminal User Interface application."""

import uuid
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Literal

from rich.console import Console
from rich.panel import Panel
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Static,
    TabbedContent,
    TabPane,
    Tabs,
)
from textual_fspicker import FileOpen, FileSave, Filters

from aimbat import actions, settings
from aimbat._tui._iccs_lifecycle import (
    PhaseKey,
    _IccsLifecycleMixin,
    carry_key,
    phase_keys,
    resolve_key,
    several_phases_notice,
)
from aimbat._tui._panels import ProjectPanel, SeismogramPanel, SnapshotPanel
from aimbat._tui._tools import CAUSAL_TOOL_REGISTRY, TOOL_REGISTRY, VIEW_ONLY_TOOLS
from aimbat._tui.modals import (
    ActionMenuModal,
    AlignModal,
    ConfirmModal,
    HelpModal,
    InteractiveToolsModal,
    NoProjectModal,
    ParametersModal,
    PhaseSelectModal,
    SchemaStaleModal,
    SnapshotCommentModal,
    SnapshotDetailsModal,
    ToolLaunchResult,
)
from aimbat.core import (
    AmbiguousPhaseError,
    NoInitialPickError,
    RunSummary,
    build_iccs_from_snapshot,
    create_project,
    current_instance_digest,
    dump_snapshot_results,
    get_current_revision,
    is_cached_iccs,
    upgrade_project,
)
from aimbat.core._migrations import SchemaMismatchError, _build_staleness_error
from aimbat.core._project import _project_exists
from aimbat.db import engine, stale_schema_allowed
from aimbat.io import (
    DATATYPE_SUFFIXES,
    DataType,
    supports_event_creation,
    supports_pick_records_reading,
    supports_seismogram_creation,
    supports_sensor_creation,
)
from aimbat.logger import logger
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseParametersBase,
    AimbatSeismogramParameters,
    AimbatSnapshot,
    AimbatStation,
    phase_label,
)
from aimbat.plot import plot_matrix_image, plot_seismograms, plot_stack
from aimbat.types import SeismogramParameter
from aimbat.utils import exception_message
from aimbat.utils.formatters import fmt_timestamp

from ._format import tui_cell, tui_display_title

_DEFAULT_THEME = settings.tui_dark_theme
_LIGHT_THEME = settings.tui_light_theme

_MAIN_TABS = {"tab-project", "tab-seismograms", "tab-snapshots"}

# Bindings that change, replace or read the ICCS instance an alignment
# worker is changing.
_BLOCKED_WHILE_ALIGNING = frozenset(
    {
        "add_data",
        "new_snapshot",
        "open_align",
        "open_interactive_tools",
        "open_parameters",
        "select_phase",
    }
)

# Row actions that only read the database, allowed while an alignment runs.
# Any other row action is refused until it ends.
_ROW_ACTIONS_WHILE_ALIGNING = frozenset(
    {
        "preview_image",
        "preview_stack",
        "save_results",
        "show_details",
        "view_seismograms",
    }
)


# ---------------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------------


class AimbatTUI(_IccsLifecycleMixin, App[None]):
    """Root screen of the AIMBAT Terminal User Interface.

    Composes a header, an event status bar, a tabbed content area (Project,
    Live data, Snapshots) and a footer. Owns the current active event, the
    long-lived `BoundICCS` instance used by the Live data tab and the
    interactive tools (lifecycle managed by `_IccsLifecycleMixin`), and
    dispatches row actions and key bindings to the corresponding core
    functions.
    """

    TITLE = "AIMBAT"
    CSS_PATH = "aimbat.tcss"

    BINDINGS = [
        Binding("i", "add_data", "Add Data", show=True),
        Binding("p", "select_phase", "Phase", show=True),
        Binding("P", "open_parameters", "Parameters", show=True),
        Binding("t", "open_interactive_tools", "Tools", show=True),
        Binding("a", "open_align", "Align", show=True),
        Binding("n", "new_snapshot", "New Snapshot", show=True),
        Binding("r", "refresh", "Refresh", show=True),
        Binding("c", "toggle_theme", "Theme", show=True),
        Binding("?", "show_help", "Help", show=True),
        Binding("H", "vim_left", "Vim left", show=False),
        Binding("L", "vim_right", "Vim right", show=False),
        Binding("q", "quit", "Quit", show=True),
    ]

    def compose(self) -> ComposeResult:
        """Build the header, event bar, tabbed panels and footer."""
        yield Header()
        yield Static(id="event-bar")
        with TabbedContent(initial="tab-project"):
            with TabPane("Project", id="tab-project"):
                yield ProjectPanel()
            with TabPane("Live data", id="tab-seismograms"):
                yield SeismogramPanel()
            with TabPane("Snapshots", id="tab-snapshots"):
                yield SnapshotPanel()
        yield Footer()

    def on_mount(self) -> None:
        """Initialise TUI state and start the application.

        If no project exists in the current directory, prompts to create
        one. If a project exists but its database schema is out of date,
        prompts to upgrade before entry is allowed. Otherwise creates the
        ICCS instance for the current phase (if any) and populates all
        panels. Also starts the periodic ICCS staleness check.
        """
        self._init_iccs_lifecycle()
        self._current_event_id: uuid.UUID | None = None
        self._current_phase: PhaseKey | None = None
        self._active_tab: str = "tab-project"

        self.theme = _DEFAULT_THEME

        logger.info("TUI started.")
        with stale_schema_allowed():
            exists = _project_exists(engine)
            stale = (
                _build_staleness_error(get_current_revision(engine)) if exists else None
            )
        if not exists:
            self.push_screen(NoProjectModal(), self._on_no_project_modal)
        elif stale is not None:
            self.push_screen(
                SchemaStaleModal(str(stale), stale.upgradeable),
                self._on_schema_stale_modal,
            )
        else:
            self._create_iccs()
            self.refresh_all()

    def _on_no_project_modal(self, create: bool | None) -> None:
        """Handle the result of `NoProjectModal`.

        Creates a new project and the ICCS instance if the user opted in,
        otherwise exits the application.

        Args:
            create: Whether the user chose to create a new project.
        """
        if create:
            logger.info("User chose to create a new project.")
            create_project(engine)
            self._create_iccs()
            self.refresh_all()
        else:
            logger.info("User declined to create a project. Exiting.")
            self.exit()

    def _on_schema_stale_modal(self, upgrade: bool | None) -> None:
        """Handle the result of `SchemaStaleModal`.

        Exits the application if the user declines to upgrade. Otherwise
        runs the database upgrade and, on success, creates the ICCS
        instance and refreshes all panels. Exits with an error message if
        the upgrade itself fails.

        Args:
            upgrade: Whether the user chose to upgrade the project database.
        """
        if not upgrade:
            logger.info("User declined to upgrade the project database. Exiting.")
            self.exit()
            return

        logger.info("User chose to upgrade the project database.")
        try:
            with stale_schema_allowed():
                upgrade_project(engine)
        except SchemaMismatchError as exc:
            logger.error(f"Automatic upgrade failed: {exc}")
            self.exit(return_code=1, message=str(exc))
            return

        self._create_iccs()
        self.refresh_all()

    @on(TabbedContent.TabActivated)
    def on_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        """Track the active main tab and focus its table.

        Updates `_active_tab`, refreshes key-binding availability, moves
        focus to the tab's `DataTable` unless a `Tabs` widget already has
        focus, and clears the highlighted row's detail panels when
        switching into an empty Live data or Snapshots tab.
        """
        if event.pane.id not in _MAIN_TABS:
            return
        self._active_tab = event.pane.id
        self.refresh_bindings()
        if not isinstance(self.focused, Tabs):
            with suppress(NoMatches):
                event.pane.query_one(DataTable).focus()
        if event.pane.id == "tab-seismograms":
            self.query_one(SeismogramPanel).clear_selection_if_empty()
        elif event.pane.id == "tab-snapshots":
            self.query_one(SnapshotPanel).clear_selection_if_empty()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Enable or disable key bindings based on the active tab and selected event.

        Args:
            action: Name of the action being checked.
            parameters: Arguments the action would be called with.

        Returns:
            Whether the action is currently available.
        """
        if self._iccs_lifecycle.aligning and action in _BLOCKED_WHILE_ALIGNING:
            return False
        if action == "add_data":
            return self._active_tab == "tab-project"
        if action == "select_phase":
            return self._current_event_id is not None and not isinstance(
                self.screen, ModalScreen
            )
        if action == "new_snapshot":
            return (
                self._active_tab == "tab-seismograms"
                and self._current_event_id is not None
            )
        if action in {"open_interactive_tools", "open_align"}:
            return (
                self._active_tab == "tab-seismograms"
                and self._current_event_id is not None
            )
        if action == "open_parameters":
            if self._current_event_id is None:
                return False
            if self._active_tab == "tab-seismograms":
                return True
            if self._active_tab == "tab-project":
                # `self.focused` is the DataTable itself when a table has
                # keyboard focus (DataTable has no focusable descendants), so
                # comparing its id directly is sufficient - this would need
                # revisiting if DataTable ever grew focusable child widgets.
                return getattr(self.focused, "id", None) == "project-event-table"
            return False
        return True

    # ------------------------------------------------------------------
    # Event selection
    # ------------------------------------------------------------------

    def _get_current_event(self, session: Session) -> AimbatEvent:
        """Return the event currently selected for processing in the TUI.

        Clears a stale `_current_event_id` if the referenced event no longer
        exists.

        Args:
            session: Database session used to look up the event.

        Returns:
            The currently selected event.

        Raises:
            NoResultFound: If no event has been selected, or the previously
                selected event no longer exists.
        """
        if self._current_event_id is not None:
            event = session.get(AimbatEvent, self._current_event_id)
            if event is not None:
                return event
            self._current_event_id = None
            self._current_phase = None
        raise NoResultFound("No event selected")

    def _get_current_phase(self, session: Session) -> AimbatPhase:
        """Return the selected phase of the current event.

        Without a selected phase, returns the event's only phase.

        Raises:
            NoResultFound: If no event is selected, or it has no phase of
                the selected name and component, or no phase at all.
            AmbiguousPhaseError: If no phase is selected and the event has
                several phases.
        """
        return resolve_key(
            session, self._get_current_event(session).id, self._current_phase
        )

    # ------------------------------------------------------------------
    # Suspend helper
    # ------------------------------------------------------------------

    @contextmanager
    def _suspend(self, label: str | None = None) -> Generator[None]:
        """Suspend Textual and handle errors gracefully.

        If `label` is given, a panel is shown with a "close matplotlib to
        return" hint. Any exception raised inside the block (including
        `KeyboardInterrupt`) is shown in the terminal while still suspended,
        then re-raised after Textual has fully resumed so callers can log it
        or update state - callers should not also display it to the user
        (e.g. via `self.notify`), since it was already shown here.
        """
        console = Console()
        caught: BaseException | None = None
        with self.suspend():
            console.clear()
            if label is not None:
                console.print(
                    Panel(
                        f"[bold]{label}[/bold]\n\nClose the matplotlib window to return to AIMBAT.",
                        title="Interactive Tool Running",
                        border_style="bright_blue",
                        padding=(1, 4),
                    )
                )
            try:
                yield
            except KeyboardInterrupt as exc:
                caught = exc
                console.print("\n[bold yellow]Cancelled.[/bold yellow]")
                console.input("\n[dim]Press Enter to return to AIMBAT...[/dim]")
            except Exception as exc:
                caught = exc
                console.print(f"\n[bold red]Error:[/bold red] {exc}")
                console.input("\n[dim]Press Enter to return to AIMBAT...[/dim]")
            finally:
                console.clear()
        if caught is not None:
            raise caught

    # ------------------------------------------------------------------
    # Data refresh
    # ------------------------------------------------------------------

    def refresh_all(self) -> None:
        """Refresh every panel to reflect the current database state.

        The default choice after any mutation. A targeted
        `<Panel>.refresh_data(...)` call is appropriate only when no other
        panel's displayed data (including `column_property` counts and the
        live quality getters) is affected by the change; record that
        reasoning as a comment at the call site.

        The event bar and all three panels share one session, so the id pool
        `uuid_shortener` caches on it is fetched once for the whole refresh
        rather than once per panel.
        """
        self.refresh_bindings()
        with Session(engine) as session:
            phase = self._resolved_phase(session)
            event_id = None if phase is None else phase.event_id
            phase_id = None if phase is None else phase.id
            key = None if phase is None else (phase.name, phase.component)
            self._refresh_event_bar(session, phase)
            self.query_one(ProjectPanel).refresh_data(
                session, self._current_event_id, key
            )
            # While an alignment changes the instance, the table shows the
            # stored CC values instead of reading it.
            bound = (
                None if self._iccs_lifecycle.aligning else self._iccs_lifecycle.bound
            )
            self.query_one(SeismogramPanel).refresh_data(
                session, event_id, phase_id, bound
            )
            self.query_one(SnapshotPanel).refresh_data(session, event_id, phase_id)

    def _resolved_phase(self, session: Session) -> AimbatPhase | None:
        """Return the current phase, or `None` while there is none to process."""
        try:
            return self._get_current_phase(session)
        except (NoResultFound, AmbiguousPhaseError):
            return None

    def _refresh_event_bar(self, session: Session, phase: AimbatPhase | None) -> None:
        """Update the status bar with the current event's time, location and ICCS status.

        Shows a prompt to select an event or add data when no event is
        selected, or an error message if the current event could not be
        loaded.

        Args:
            session: Database session to read the current event with.
            phase: The current phase, or `None` while there is none.
        """
        bar = self.query_one("#event-bar", Static)
        try:
            event = self._get_current_event(session)
            if self._iccs_lifecycle.aligning:
                iccs_status = " ◐ aligning"
            elif self._iccs_lifecycle.ready:
                iccs_status = " ● ICCS ready"
            else:
                iccs_status = " ○ no ICCS"
            time_str = fmt_timestamp(event.time) if event.time else "unknown"
            lat = f"{event.latitude:.3f}°"
            lon = f"{event.longitude:.3f}°"
            phase_str = (
                phase_label(phase.name, phase.component)
                if phase is not None
                else "[yellow]select a phase (p)[/yellow]"
            )
            bar.update(
                f"▶ {time_str}  |  {lat}, {lon}  |  {phase_str}  [dim]{iccs_status}  "
                + "switch events on the Project tab[/dim]"
            )
        except NoResultFound:
            has_events = session.exec(select(AimbatEvent)).first() is not None
            if has_events:
                bar.update(
                    "[red]No event selected: select one on the Project tab[/red]"
                )
            else:
                bar.update("[red]No data in project: press i to add data[/red]")
        except RuntimeError as exc:
            bar.update(f"[red]{exc}[/red]")

    # ------------------------------------------------------------------
    # Row event handlers
    # ------------------------------------------------------------------

    @on(ProjectPanel.RowActionChosen)
    def _project_row_action_chosen(self, message: ProjectPanel.RowActionChosen) -> None:
        """Dispatch a row action chosen on the Project tab."""
        self._handle_row_action(message.tab, message.item_id, message.action)

    @on(SeismogramPanel.RowActionChosen)
    def _seismogram_row_action_chosen(
        self, message: SeismogramPanel.RowActionChosen
    ) -> None:
        """Dispatch a row action chosen on the Live data tab."""
        self._handle_row_action("tab-seismograms", message.item_id, message.action)

    @on(SnapshotPanel.ActionChosen)
    def _snapshot_action_chosen(self, message: SnapshotPanel.ActionChosen) -> None:
        """Dispatch a row action chosen on the Snapshots tab.

        Preview and results-saving actions are handled directly since they
        carry extra `context`/`all_seismograms` options not shared with the
        other tabs' row actions; all other actions go through
        `_handle_row_action`.
        """
        if message.action == "preview_stack":
            self._preview_snapshot_plot(
                message.item_id, "stack", message.context, message.all_seismograms
            )
        elif message.action == "preview_image":
            self._preview_snapshot_plot(
                message.item_id, "image", message.context, message.all_seismograms
            )
        elif message.action == "save_results":
            self._save_snapshot_results(message.item_id)
        else:
            self._handle_row_action("tab-snapshots", message.item_id, message.action)

    # ------------------------------------------------------------------
    # Row-action menu helpers
    # ------------------------------------------------------------------

    def _handle_row_action(self, tab: str, item_id: str, action: str | None) -> None:
        """Route a row action chosen from a table's action menu or footer hotkey to its handler.

        Args:
            tab: ID of the tab the row belongs to.
            item_id: ID of the row's underlying database entity.
            action: Action key chosen, or `None` if the menu was cancelled.
        """
        if (
            self._iccs_lifecycle.aligning
            and action is not None
            and action not in _ROW_ACTIONS_WHILE_ALIGNING
        ):
            self.notify("Alignment running: wait for it to finish", severity="warning")
            return
        if action == "delete":
            self._confirm_delete(tab, item_id)
        elif action == "select":
            self._select_event(item_id)
        elif action == "toggle_completed":
            self._toggle_event_completed(item_id)
        elif action == "view_seismograms":
            self._view_seismograms(tab, item_id)
        elif action == "rollback":
            self._confirm_rollback(item_id)
        elif action == "show_details":
            self._show_snapshot_details(item_id)
        elif action == "toggle_select":
            self._toggle_seismogram_bool(item_id, SeismogramParameter.SELECT)
        elif action == "toggle_flip":
            self._toggle_seismogram_bool(item_id, SeismogramParameter.FLIP)
        elif action == "reset":
            self._reset_seismogram_parameters(item_id)

    def _select_event(self, item_id: str) -> None:
        """Make the given event the active event and rebuild its ICCS instance.

        The current phase, whether selected or the previous event's only
        phase, is kept if the event has a phase of that name and component.
        Otherwise the event's only phase of that name is selected, if there
        is one. An event with several phases and no kept phase opens the
        phase picker before any instance is built.
        """
        logger.debug(f"User selected event {item_id[:8]}.")
        event_id = uuid.UUID(item_id)
        with Session(engine) as session:
            previous = self._resolved_phase(session)
            keys = phase_keys(session, event_id)
        carried = (
            self._current_phase
            if previous is None
            else (previous.name, previous.component)
        )
        self._current_event_id = event_id
        self._current_phase = carry_key(carried, keys)
        self.notify("Event selected", timeout=2)
        if self._current_phase is None and len(keys) > 1:
            self._iccs_lifecycle.clear()
            self.refresh_all()
            self.push_screen(PhaseSelectModal(event_id), self._on_phase_chosen)
            return
        self._create_iccs()
        self.refresh_all()

    def action_select_phase(self) -> None:
        """Open the phase picker for the active event."""
        if self._current_event_id is None or isinstance(self.screen, ModalScreen):
            return
        with Session(engine) as session:
            if not phase_keys(session, self._current_event_id):
                self.notify("The event has no phases.", severity="warning")
                return
            phase = self._resolved_phase(session)
        self.push_screen(
            PhaseSelectModal(
                self._current_event_id, None if phase is None else phase.id
            ),
            self._on_phase_chosen,
        )

    def _on_phase_chosen(self, phase_id: str | None) -> None:
        """Make the chosen phase the current phase and rebuild its ICCS instance.

        Args:
            phase_id: ID of the chosen phase, or `None` if none was chosen.
        """
        if phase_id is None:
            return
        with Session(engine) as session:
            current = self._resolved_phase(session)
            chosen = session.get(AimbatPhase, uuid.UUID(phase_id))
            if chosen is None:
                return
            key = (chosen.name, chosen.component)
        label = phase_label(*key)
        logger.debug(f"User selected phase {label}.")
        self._current_phase = key
        if (
            current is not None
            and current.id == chosen.id
            and self._iccs_lifecycle.ready
        ):
            return
        self._create_iccs()
        self.refresh_all()
        self.notify(f"Phase {label} selected", timeout=2)

    def _toggle_event_completed(self, item_id: str) -> None:
        """Flip the `completed` flag of a phase of the given event.

        Uses the selected phase for the active event and the only phase for
        any other event. Another event with several phases opens the phase
        picker for that event first.
        """
        logger.debug(f"User toggled completed flag for event {item_id[:8]}.")
        event_id = uuid.UUID(item_id)
        key = self._current_phase if event_id == self._current_event_id else None

        def toggle(phase_id: uuid.UUID | None) -> None:
            try:
                if phase_id is None:
                    with Session(engine) as session:
                        phase_id = resolve_key(session, event_id, key).id
                actions.toggle_phase_completed(phase_id)
                self.refresh_all()
                self.notify("Completed flag toggled", timeout=2)
            except Exception as exc:
                self.notify(str(exc), severity="error")

        with Session(engine) as session:
            phase_count = len(phase_keys(session, event_id))
        if key is None and phase_count > 1:

            def on_chosen(chosen: str | None) -> None:
                if chosen is not None:
                    toggle(uuid.UUID(chosen))

            self.push_screen(PhaseSelectModal(event_id), on_chosen)
            return
        toggle(None)

    def _view_seismograms(self, tab: str, item_id: str) -> None:
        """Suspend the TUI and show a matplotlib plot of seismograms for an event or station.

        A station's plot shows the component of the current phase, or every
        component when no phase is selected.

        Args:
            tab: Tab the row belongs to; determines whether `item_id`
                refers to an event or a station.
            item_id: ID of the event or station whose seismograms to plot.
        """
        item_uuid = uuid.UUID(item_id)
        try:
            with self._suspend("View seismograms"), Session(engine) as session:
                if tab == "project-events":
                    event = session.get(AimbatEvent, item_uuid)
                    if event is None:
                        return
                    plot_seismograms(event, return_fig=False)
                else:
                    station = session.get(AimbatStation, item_uuid)
                    if station is None:
                        return
                    component = (
                        self._current_phase[1]
                        if self._current_phase is not None
                        else None
                    )
                    plot_seismograms(station, return_fig=False, component=component)
        except KeyboardInterrupt:
            pass
        except Exception as exc:
            logger.exception(f"Viewing seismograms failed: {exc}")

    def _toggle_seismogram_bool(self, item_id: str, param: SeismogramParameter) -> None:
        """Flip a boolean seismogram parameter (select or flip) and update the in-memory ICCS instance.

        Persists the new value to the database, mutates the matching
        seismogram in the live ICCS instance directly so the Live data table
        keeps its cross-correlation values, then refreshes every panel.

        Args:
            item_id: ID of the seismogram to update.
            param: Boolean parameter to toggle.
        """
        logger.debug(f"User toggled {param} for seismogram {item_id[:8]}.")
        try:
            seis_uuid = uuid.UUID(item_id)
            with Session(engine) as session:
                phase_id = self._get_current_phase(session).id
                parameters = session.exec(
                    select(AimbatSeismogramParameters)
                    .where(AimbatSeismogramParameters.phase_id == phase_id)
                    .where(AimbatSeismogramParameters.seismogram_id == seis_uuid)
                ).one()
                new_value = not getattr(parameters, param)
                before = current_instance_digest(session, phase_id)
            actions.set_seismogram_parameters(phase_id, [seis_uuid], {param: new_value})
            bound = self._iccs_lifecycle.bound
            iccs_seis = (
                None
                if bound is None
                else next(
                    (
                        s
                        for s in bound.iccs.seismograms
                        if s.extra.get("id") == seis_uuid
                    ),
                    None,
                )
            )
            if bound is not None and iccs_seis is not None:
                if bound.is_stale(phase_id, before) or not is_cached_iccs(bound):
                    # Changing it in place would mark an instance that missed
                    # an earlier change as current, or build a new one on this
                    # thread.
                    self._discard_iccs(phase_id)
                else:
                    # The instance matches the stored parameters again only
                    # because the database was written first and
                    # `clear_cache` drops the cached CC values, so
                    # `prepare_iccs` reuses it and rewrites `iccs_cc`.
                    try:
                        setattr(iccs_seis, param, new_value)
                        bound.iccs.clear_cache()
                        with Session(engine) as session:
                            bound.mark_current(session)
                        refreshed = actions.prepare_iccs(phase_id)
                    except Exception:
                        self._discard_iccs(phase_id)
                        raise
                    if refreshed is not bound:
                        self._iccs_lifecycle.assign(refreshed)
            # A select/flip change can leave the MCCC results out of date.
            # Refresh everything so the Project panel's quality readouts drop
            # them.
            self.refresh_all()
            self.notify(f"{param} toggled", timeout=2)
        except NoInitialPickError:
            self.notify(
                f"The seismogram has no initial pick, so {param} has no effect.",
                severity="warning",
            )
        except AmbiguousPhaseError as exc:
            self.notify(several_phases_notice(exc), severity="warning")
        except Exception as exc:
            self.notify(str(exc), severity="error")

    def _reset_seismogram_parameters(self, item_id: str) -> None:
        """Reset a seismogram's processing parameters to their defaults."""
        logger.debug(f"User reset parameters for seismogram {item_id[:8]}.")
        try:
            seis_uuid = uuid.UUID(item_id)
            with Session(engine) as session:
                phase_id = self._get_current_phase(session).id
                before = current_instance_digest(session, phase_id)
            actions.reset_seismogram_parameters(phase_id, [seis_uuid])
            with Session(engine) as session:
                changed = current_instance_digest(session, phase_id) != before
            if changed:
                self._create_iccs()
            self.refresh_all()
            self.notify("Seismogram parameters reset", timeout=2)
        except AmbiguousPhaseError as exc:
            self.notify(several_phases_notice(exc), severity="warning")
        except Exception as exc:
            self.notify(str(exc), severity="error")

    def _confirm_delete(self, tab: str, item_id: str) -> None:
        """Show a confirmation dialog, then delete the row's entity if confirmed.

        Args:
            tab: Tab the row belongs to; determines which entity type
                `item_id` refers to (event, station, seismogram or
                snapshot).
            item_id: ID of the entity to delete.
        """
        messages = {
            "project-events": "Delete this event and all its data?",
            "project-stations": "Delete this station with its sensors and seismograms?",
            "tab-seismograms": "Delete this seismogram?",
            "tab-snapshots": "Delete this snapshot?",
        }
        msg = messages.get(tab)
        if not msg:
            return

        def on_confirm(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                if tab == "project-events":
                    logger.info(f"User confirmed deletion of event {item_id[:8]}.")
                    actions.delete_events([uuid.UUID(item_id)])
                    if self._current_event_id == uuid.UUID(item_id):
                        self._current_event_id = None
                        self._current_phase = None
                        self._iccs_lifecycle.clear()
                    self.refresh_all()
                    self.notify("Event deleted", timeout=2)
                elif tab == "project-stations":
                    logger.info(f"User confirmed deletion of station {item_id[:8]}.")
                    actions.delete_stations([uuid.UUID(item_id)])
                    self._create_iccs()
                    self.refresh_all()
                    self.notify("Station deleted", timeout=2)
                elif tab == "tab-seismograms":
                    logger.info(f"User confirmed deletion of seismogram {item_id[:8]}.")
                    actions.delete_seismograms([uuid.UUID(item_id)])
                    self._create_iccs()
                    self.refresh_all()
                    self.notify("Seismogram deleted", timeout=2)
                elif tab == "tab-snapshots":
                    logger.info(f"User confirmed deletion of snapshot {item_id[:8]}.")
                    actions.delete_snapshots([uuid.UUID(item_id)])
                    self.refresh_all()
                    self.notify("Snapshot deleted", timeout=2)
            except Exception as exc:
                logger.exception(f"Deletion failed: {exc}")
                self.notify(str(exc), severity="error")

        self.push_screen(ConfirmModal(msg), on_confirm)

    def _show_snapshot_details(self, snap_id: str) -> None:
        """Open a modal listing the phase parameters captured in a snapshot."""
        try:
            with Session(engine) as session:
                snap = session.get(AimbatSnapshot, uuid.UUID(snap_id))
                if snap is None:
                    return
                data = snap.phase_parameters_snapshot.model_dump(mode="json")
            rows: list[tuple[str, str]] = []
            for attr in AimbatPhaseParametersBase.model_fields:
                title = tui_display_title(AimbatPhaseParametersBase, attr)
                display = str(tui_cell(AimbatPhaseParametersBase, title, data[attr]))
                rows.append((title, display))
            self.push_screen(SnapshotDetailsModal(f"Snapshot  {snap_id[:8]}", rows))
        except Exception as exc:
            self.notify(str(exc), severity="error")

    def _save_snapshot_results(self, snap_id: str) -> None:
        """Prompt for a file path and write a snapshot's results to it as JSON."""
        default_name = f"results_{snap_id[:8]}.json"

        def on_path(path: Path | None) -> None:
            if path is None:
                return
            import json

            try:
                with Session(engine) as session:
                    data = dump_snapshot_results(session, uuid.UUID(snap_id))
                path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                logger.info(f"Snapshot results saved to {path}.")
                self.notify(f"Results saved to {path.name}", timeout=3)
            except Exception as exc:
                logger.exception(f"Failed to save snapshot results: {exc}")
                self.notify(str(exc), severity="error")

        self.push_screen(
            FileSave(".", title="Save results", default_file=default_name), on_path
        )

    def _preview_snapshot_plot(
        self, snap_id: str, plot_type: str, context: bool, all_seis: bool
    ) -> None:
        """Suspend the TUI and show a matplotlib stack or matrix-image plot rebuilt from a snapshot.

        Args:
            snap_id: ID of the snapshot to rebuild ICCS from.
            plot_type: Either `"stack"` or `"image"`.
            context: Whether to plot the context window rather than the CC window.
            all_seis: Whether to include seismograms not currently selected.
        """
        logger.debug(f"User previewing {plot_type} plot for snapshot {snap_id[:8]}.")
        try:
            with self._suspend("Previewing snapshot"):
                with Session(engine) as session:
                    bound = build_iccs_from_snapshot(session, uuid.UUID(snap_id))
                if plot_type == "stack":
                    plot_stack(bound.iccs, context, all_seis, return_fig=False)
                else:
                    plot_matrix_image(bound.iccs, context, all_seis, return_fig=False)
        except KeyboardInterrupt:
            pass
        except Exception as exc:
            logger.exception(f"Snapshot preview failed: {exc}")

    def _confirm_rollback(self, snap_id: str) -> None:
        """Show a confirmation dialog, then roll the current phase back to a snapshot if confirmed."""

        def on_confirm(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                logger.info(f"User confirmed rollback to snapshot {snap_id[:8]}.")
                actions.rollback_to_snapshot(uuid.UUID(snap_id))
                self._create_iccs()
                self.refresh_all()
                if self._active_tab == "tab-snapshots":
                    self.query_one(TabbedContent).active = "tab-seismograms"
                self.notify("Rolled back to snapshot", timeout=3)
            except Exception as exc:
                logger.exception(f"Rollback failed: {exc}")
                self.notify(str(exc), severity="error")

        self.push_screen(ConfirmModal("Roll back to this snapshot?"), on_confirm)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_open_parameters(self) -> None:
        """Open the parameters modal for the current phase, recreating ICCS if changed."""
        logger.debug("User opened parameters modal.")
        try:
            with Session(engine) as session:
                phase_id = self._get_current_phase(session).id
        except NoResultFound:
            if self._drop_missing_phase():
                return
            self.notify(
                "No event selected: select one on the Project tab",
                severity="warning",
            )
            return
        except AmbiguousPhaseError as exc:
            self.notify(several_phases_notice(exc), severity="warning")
            return

        def on_close(changed: bool | None) -> None:
            if changed:
                logger.info("Parameters changed; recreating ICCS.")
                self._create_iccs()
                self.refresh_all()

        self.push_screen(ParametersModal(phase_id), on_close)

    def action_add_data(self) -> None:
        """Prompt for a data type, then a data source, and add it to the project."""
        data_types = [
            (dt.value, dt.name.replace("_", " "))
            for dt in DataType
            if supports_sensor_creation(dt)
            or supports_event_creation(dt)
            or supports_seismogram_creation(dt)
            or supports_pick_records_reading(dt)
        ]

        def on_type(selected: str | None) -> None:
            if selected is None:
                return
            data_type = DataType(selected)
            label = data_type.name.replace("_", " ")

            def on_file(path: Path | None) -> None:
                if path is None:
                    return
                try:
                    result = actions.add_data([path], data_type)
                    logger.info(f"User added data file: {path}.")
                    self.notify(f"Added: {path.name}", severity="information")
                    for warning in result.warnings:
                        self.notify(warning, severity="warning")
                    self.refresh_all()
                except Exception as exc:
                    logger.exception(f"Failed to add data file {path}: {exc}")
                    self.notify(exception_message(exc), severity="error")

            self.push_screen(
                FileOpen(
                    ".",
                    title=f"Add {label}",
                    filters=Filters(
                        (
                            f"{label} files",
                            lambda p: p.suffix.lower() in DATATYPE_SUFFIXES[data_type],
                        ),
                        ("All files", lambda _: True),
                    ),
                ),
                on_file,
            )

        self.push_screen(ActionMenuModal("Add Data", data_types), on_type)

    def action_open_interactive_tools(self) -> None:
        """Open the interactive tools menu and run the chosen tool."""
        if not self._require_iccs():
            return

        def on_result(result: ToolLaunchResult | None) -> None:
            if result is not None:
                self._run_tool(
                    result.tool, result.context, result.all_seismograms, result.causal
                )

        self.push_screen(InteractiveToolsModal(), on_result)

    def _run_tool(
        self, tool: str, context: bool, all_seis: bool, causal: bool | None
    ) -> None:
        """Run an interactive tool from `TOOL_REGISTRY` or `CAUSAL_TOOL_REGISTRY`.

        Uses the long-lived ICCS instance so waveform data do not need to be
        reloaded. Suspends the TUI while the tool's matplotlib window is
        open and refreshes all panels once it closes.

        Args:
            tool: Key identifying the tool in the registry.
            context: Whether to operate on the context window rather than
                the CC window.
            all_seis: Whether to include seismograms not currently selected.
            causal: Zero-phase/causal filter setting; only meaningful for
                tools in `CAUSAL_TOOL_REGISTRY`, otherwise `None`.
        """
        logger.debug(
            f"User launched interactive tool '{tool}' (context={context}, "
            + f"all_seis={all_seis}, causal={causal})."
        )
        bound = self._iccs_lifecycle.bound
        if bound is None:
            self.notify("ICCS not ready: please wait", severity="warning")
            return
        iccs = bound.iccs
        is_causal_tool = tool in CAUSAL_TOOL_REGISTRY
        label = (
            CAUSAL_TOOL_REGISTRY[tool][0] if is_causal_tool else TOOL_REGISTRY[tool][0]
        )

        try:
            # No session is held across the tool: it blocks for as long as its
            # plot window is open, and opens a short-lived one of its own
            # afterwards if it has something to save.
            with self._suspend(label):
                if is_causal_tool:
                    if causal is None:
                        raise RuntimeError(f"Tool {tool} needs a causal setting.")
                    CAUSAL_TOOL_REGISTRY[tool][1](
                        bound.phase_id, iccs, context, all_seis, causal
                    )
                else:
                    TOOL_REGISTRY[tool][1](bound.phase_id, iccs, context, all_seis)
        except KeyboardInterrupt:
            self.notify(f"{label} cancelled", timeout=2)
            if tool not in VIEW_ONLY_TOOLS:
                self._discard_iccs(bound.phase_id)
            return
        except Exception as exc:
            logger.exception(f"Interactive tool '{tool}' raised: {exc}")
            if tool not in VIEW_ONLY_TOOLS:
                self._discard_iccs(bound.phase_id)
            return

        if tool in VIEW_ONLY_TOOLS:
            # A display-only tool changed nothing; just repaint. Deliberately
            # leave the instance digest alone - updating it would mask an external
            # commit (a CLI edit, an align worker) made while the plot window
            # was open, so the staleness poller could no longer rebuild.
            self.refresh_all()
        else:
            # The tool persisted a parameter or pick change, so the stored
            # iccs_cc is out of date. Rebuild the instance (which re-persists
            # iccs_cc and refreshes every panel), matching the Parameters
            # modal's on-close behaviour.
            self._create_iccs()
        self.notify("Done", timeout=2)

    def action_open_align(self) -> None:
        """Open the alignment menu and run the chosen algorithm (ICCS or MCCC)."""
        if not self._require_iccs():
            return

        def on_result(result: tuple[str, bool, bool, bool] | None) -> None:
            if result is None:
                return
            # Re-checked here, not just in the guard above: the modal is
            # async, so the staleness poll can clear the instance via
            # `_create_iccs()` while it is open.
            bound = self._iccs_lifecycle.bound
            if bound is None:
                self.notify("ICCS not ready: please wait", severity="warning")
                return
            if not self._iccs_lifecycle.start_aligning():
                return
            self.refresh_all()
            self._run_align_tool(bound.phase_id, *result)

        self.push_screen(AlignModal(), on_result)

    @work(thread=True)
    def _run_align_tool(
        self,
        phase_id: uuid.UUID,
        algorithm: str,
        autoflip: bool,
        autoselect: bool,
        all_seis: bool,
    ) -> None:
        """Run ICCS or MCCC in a background thread and post the result to the main thread.

        The run changes the phase's cached ICCS instance in place. The
        caller sets `IccsLifecycle.aligning` first, which keeps the main
        thread from reading or replacing the instance until
        `_end_alignment` clears it, once this thread is done.

        Args:
            phase_id: ID of the phase to align.
            algorithm: Either `"iccs"` or `"mccc"`.
            autoflip: Whether ICCS should automatically flip polarity-reversed
                seismograms.
            autoselect: Whether ICCS should automatically deselect
                poorly-correlated seismograms.
            all_seis: Whether MCCC should run over all seismograms rather
                than only the selected ones.
        """
        logger.debug(
            f"Alignment worker starting: algorithm={algorithm!r}, autoflip="
            + f"{autoflip!r}, autoselect={autoselect!r}, all_seis={all_seis!r}."
        )
        failed = False
        try:
            summary = RunSummary("Alignment complete", warning=False)
            try:
                if algorithm == "iccs":
                    summary = actions.run_iccs(
                        phase_id, autoflip=autoflip, autoselect=autoselect
                    ).summary
                elif algorithm == "mccc":
                    summary = actions.run_mccc(
                        phase_id, all_seismograms=all_seis
                    ).summary
            except Exception as exc:
                logger.exception(f"Alignment worker error ({algorithm}): {exc}")
                self.call_from_thread(self.notify, str(exc), severity="error")
                failed = True
                return
            self.call_from_thread(
                self._post_align_complete,
                summary.message,
                "warning" if summary.warning else "information",
            )
        finally:
            # Ended from this thread, not from the worker's state: Textual
            # marks a cancelled thread worker CANCELLED while the thread runs.
            with suppress(RuntimeError):  # The app has already exited.
                self.call_from_thread(self._end_alignment, phase_id if failed else None)

    def _post_align_complete(
        self, msg: str, severity: Literal["information", "warning", "error"]
    ) -> None:
        """Show the alignment result notification.

        Args:
            msg: Notification text.
            severity: Notification severity level.
        """
        # About 25 characters a second, so a multi-sentence summary stays readable.
        self.notify(msg, severity=severity, timeout=max(4, len(msg) / 25))

    def _end_alignment(self, failed_phase_id: uuid.UUID | None = None) -> None:
        """End the alignment guard once the align worker's thread is done.

        Then rebuilds the instance of a failed run, or checks the phase for
        changes made meanwhile, and refreshes every panel.

        Args:
            failed_phase_id: ID of the phase whose run failed, if it failed.
        """
        self._iccs_lifecycle.finish_aligning()
        if failed_phase_id is not None:
            self._discard_iccs(failed_phase_id)
            self.refresh_all()
        elif not self._check_iccs_staleness():
            self.refresh_all()

    def action_new_snapshot(self) -> None:
        """Prompt for an optional comment and create a snapshot of the current phase."""

        def on_comment(comment: str | None) -> None:
            if comment is None:
                return
            try:
                logger.info(f"User creating snapshot with comment={comment!r}.")
                with Session(engine) as session:
                    phase_id = self._get_current_phase(session).id
                actions.create_snapshot(phase_id, comment or None)
                self.refresh_all()
                self.notify("Snapshot created", timeout=2)
            except AmbiguousPhaseError as exc:
                self.notify(several_phases_notice(exc), severity="warning")
            except Exception as exc:
                logger.exception(f"Snapshot creation failed: {exc}")
                self.notify(str(exc), severity="error")

        self.push_screen(SnapshotCommentModal(), on_comment)

    def action_vim_left(self) -> None:
        """Switch to the previous main tab, unless a modal is open."""
        if not isinstance(self.screen, ModalScreen):
            self.query_one(TabbedContent).query_one(Tabs).action_previous_tab()

    def action_vim_right(self) -> None:
        """Switch to the next main tab, unless a modal is open."""
        if not isinstance(self.screen, ModalScreen):
            self.query_one(TabbedContent).query_one(Tabs).action_next_tab()

    def action_toggle_theme(self) -> None:
        """Toggle between the configured dark and light themes."""
        self.theme = _LIGHT_THEME if self.theme == _DEFAULT_THEME else _DEFAULT_THEME

    def action_show_help(self) -> None:
        """Open the help modal for the active tab."""
        self.push_screen(HelpModal(self._active_tab))

    def action_refresh(self) -> None:
        """Refresh all panels on demand."""
        logger.debug("User triggered manual refresh.")
        self.refresh_all()
        self.notify("Refreshed", timeout=1)


def main() -> None:
    """Run the AIMBAT TUI until it exits.

    Configures logging first, for the same reason `aimbat.app.main` does: the
    `aimbat-tui` script reaches this function without passing through the CLI
    entrypoint.

    Raises:
        RuntimeError: If the TUI exited after an unhandled exception (a
            non-zero `App.return_code`), so the process reports failure
            rather than exiting 0 despite the crash.
    """
    from aimbat.logger import configure_logging

    configure_logging()

    app = AimbatTUI()
    app.run()
    if app.return_code:
        raise RuntimeError(
            "AIMBAT TUI exited after an unhandled error - see the crash report "
            + "above for details."
        )


if __name__ == "__main__":
    main()
