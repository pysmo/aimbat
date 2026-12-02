"""Tests for the helpers of the interactive shell."""

from aimbat._cli.shell import _EVENT_FLAGS, _build_completion_dict, _extract_flag
from aimbat.app import app as aimbat_app


class TestExtractFlag:
    """Tests for the ``_extract_flag`` helper."""

    def test_no_flag_returns_none(self) -> None:
        assert _extract_flag(["event", "list"], *_EVENT_FLAGS) is None

    def test_empty_tokens_returns_none(self) -> None:
        assert _extract_flag([], *_EVENT_FLAGS) is None

    def test_space_separated_event(self) -> None:
        assert _extract_flag(["--event", "abc123"], *_EVENT_FLAGS) == "abc123"

    def test_space_separated_event_id(self) -> None:
        assert _extract_flag(["--event-id", "abc123"], *_EVENT_FLAGS) == "abc123"

    def test_equals_event(self) -> None:
        assert _extract_flag(["--event=abc123"], *_EVENT_FLAGS) == "abc123"

    def test_equals_event_id(self) -> None:
        assert _extract_flag(["--event-id=abc123"], *_EVENT_FLAGS) == "abc123"

    def test_flag_buried_in_token_list(self) -> None:
        assert (
            _extract_flag(["event", "dump", "--event", "myid"], *_EVENT_FLAGS) == "myid"
        )

    def test_flag_at_end_without_value_returns_none(self) -> None:
        # --event is the last token with no following value
        assert _extract_flag(["event", "list", "--event"], *_EVENT_FLAGS) is None

    def test_other_flags_ignored(self) -> None:
        assert _extract_flag(["--all", "--json", "--verbose"], *_EVENT_FLAGS) is None

    def test_phase_flag(self) -> None:
        tokens = ["align", "iccs", "--event", "abc", "--phase", "pP"]
        assert _extract_flag(tokens, "--phase") == "pP"


class TestBuildCompletionDict:
    """Tests for the ``_build_completion_dict`` helper."""

    def test_contains_top_level_commands(self) -> None:
        result = _build_completion_dict(aimbat_app)
        for key in ("event", "data", "station", "seismogram", "snapshot"):
            assert key in result, f"'{key}' missing from completion dict"

    def test_event_subcommands_present(self) -> None:
        result = _build_completion_dict(aimbat_app)
        event_cmds = result.get("event")
        assert isinstance(event_cmds, dict)
        for sub in ("list", "dump", "delete"):
            assert sub in event_cmds, f"'event {sub}' missing from completion dict"

    def test_help_flags_excluded(self) -> None:
        result = _build_completion_dict(aimbat_app)
        assert "--help" not in result
        assert "-h" not in result
