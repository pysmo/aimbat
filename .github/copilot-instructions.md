# GitHub Copilot Instructions for AIMBAT

## Build, Test, and Lint

Dependencies are managed with **uv**. All commands assume the virtualenv is active or are prefixed with `uv run`.

```bash
# Install all dependencies
make sync                          # uv sync --locked --all-extras

# Format and lint
make format                        # ruff check --fix + ruff format
make lint                          # ruff check + ruff format --check
uv run ruff check --fix .          # auto-fix ruff issues
uv run ruff format .               # format code (replaces black)

# Type checking
make mypy                          # uv run pytest --mypy -m mypy src tests

# Run the tests in parallel (includes mypy)
make tests                         # skips tests marked slow
make tests-full                    # all tests, including slow functional ones

# Run a single test file or test
uv run pytest tests/unit/test_foo.py
uv run pytest tests/unit/test_foo.py::test_specific_function
```

Configuration: `pyproject.toml` (pytest, mypy, ruff, coverage). Tests run against Python 3.13–3.15 in CI via tox.

## Design goals

AIMBAT is not just a tool for producing delay times for tomographic inversions. The quality metrics it accumulates during alignment — ICCS cross-correlation coefficients, MCCC timing errors, CC means and standard deviations, and global RMSE — are scientifically interesting in their own right. Analysis of these metrics after alignment is a primary use case and should be treated as a first-class output, not an afterthought. The Python API is the primary interface for this kind of post-processing analysis; the CLI and TUI are workflow tools for interactive alignment, not the end of the pipeline.

## Architecture

AIMBAT is a seismological tool for automated and interactive measurement of body-wave arrival times. It reads seismograms and their initial picks from data sources (SAC, miniSEED, JSON) and stores state in a SQLite database.

### Module Layout

```
src/aimbat/
├── app.py           # Cyclopts CLI root, registers all subcommands
├── _cli/            # CLI commands (thin layer, writes go through actions/)
├── _tui/            # Textual TUI application
├── actions/         # One function per user action: own session, one commit
├── core/            # Building blocks: flush only, the caller commits (one module per record type, plus:)
│   ├── _data.py          # Data ingestion entry point
│   ├── _phase.py         # Phases, their members' parameters, phase selection (resolve_phase)
│   ├── _pick.py          # Initial picks
│   ├── _iccs.py          # ICCS/MCCC alignment (wraps pysmo.tools.iccs), caches the BoundICCS of the last phase used
│   ├── _snapshot.py      # Parameter and quality capture for rollback/comparison
│   ├── _prune.py         # Deletion of seismograms whose data source has vanished
│   ├── _project.py       # Project creation and deletion
│   ├── _migrations.py    # Alembic wrappers and the schema staleness check
│   ├── _session.py       # Session helpers
│   └── _validity.py      # Parameter digests that decide whether quality values are valid
├── models/          # SQLModel ORM definitions (events, seismograms, stations, etc.)
│   ├── _models.py        # All table models
│   ├── _parameters.py    # Parameter bases and ParameterSpec (what each parameter affects)
│   ├── _quality.py       # AimbatPhaseQualityBase, AimbatSeismogramQualityBase
│   └── _readers.py       # Read models for display and export
├── plot/            # Matplotlib plots and interactive tools
├── types/           # Custom Pydantic and SQLAlchemy types
├── io/              # Data source I/O: _base.py defines the interface; sac.py, mseed.py implement it
├── utils/           # Shared helpers (JSON→table, UUID truncation, styling, sample data)
├── _migrations/     # Alembic migrations (a single baseline before v2)
├── _config.py       # Global Settings (pydantic-settings, env prefix AIMBAT_)
├── db.py            # SQLite engine singleton (foreign keys enforced via PRAGMA)
└── logger.py        # Loguru-based logging
```

### Data Flow

1. Data are ingested via `aimbat data add` → `actions` → `core/_data.py` → `io/` → stored in SQLite. Import brings observations only (station, event, seismogram, initial picks) and refuses what the models cannot represent; it never creates a phase
2. A phase (`aimbat phase add NAME COMPONENT`) is one phase name on one component of an event, the unit of processing. Its members are the seismograms of the event on that component
3. Commands that act on a phase take `--event` (alias `--event-id`), `--phase` and `--component`, defaulting to the `DEFAULT_EVENT_ID`, `DEFAULT_PHASE` and `DEFAULT_COMPONENT` environment variables; nothing about the selection is stored in the project. `core` and `actions` functions take the phase or its ID directly
4. ICCS (Iterative Cross-Correlation and Stack) aligns the members of a phase that have an initial pick: `core/_iccs.py` wraps `pysmo.tools.iccs` and caches the `BoundICCS` of the most recently used phase; ICCS CC values are written to `AimbatSeismogramQuality` whenever an instance is built
5. MCCC (Multi-Channel Cross-Correlation) refines arrival time picks; results are written to `AimbatPhaseQuality` and `AimbatSeismogramQuality`
6. Snapshots (`core/_snapshot.py`) capture a point-in-time copy of the parameters **and** quality of a phase and its members; initial picks are not frozen

### Transactions

- `core` functions flush but never commit. A caller can combine several of them in one transaction and commit once.
- `aimbat.actions` is the write path for the CLI, shell, TUI and plot tools. Each action opens a session, validates its input, commits once and evicts the caches its commit made stale. List-taking actions are all or nothing.
- Reads may call `core` directly. A read that builds an ICCS instance writes CC values, so it goes through `actions.prepare_iccs`.

### Key Models

Parameters and quality follow the same three-layer pattern:

| Layer | Parameters | Quality |
|-------|-----------|---------|
| Base (fields only) | `AimbatPhaseParametersBase` / `AimbatSeismogramParametersBase` | `AimbatPhaseQualityBase` / `AimbatSeismogramQualityBase` |
| Live table (one row per phase / member of a phase) | `AimbatPhaseParameters` / `AimbatSeismogramParameters` | `AimbatPhaseQuality` / `AimbatSeismogramQuality` |
| Snapshot table (point-in-time copy) | `AimbatPhaseParametersSnapshot` / `AimbatSeismogramParametersSnapshot` | `AimbatPhaseQualitySnapshot` / `AimbatSeismogramQualitySnapshot` |

- **AimbatEvent**: seismic event; its phases hang off it
- **AimbatSeismogram**: links to AimbatEvent + AimbatStation, unique on both; its component is the last character of the channel code; delegates `data` to the data source
- **AimbatPick**: an initial pick, an observation: `seismogram_id`, `phase_name`, `time`, unique on (`seismogram_id`, `phase_name`). The initial pick of a member is found by key; nothing refers to a pick
- **AimbatPhase**: `event_id`, `name`, `component`, unique on all three; owns its parameters (with `completed`), quality and snapshots
- **AimbatSeismogramParameters**: one seismogram in one phase: `refined_pick`, `flip`, `select`, unique on (`phase_id`, `seismogram_id`). One function (`create_member_parameters`) creates them, on `phase add` and on import of a new seismogram
- **AimbatSeismogramQuality**: live quality of a member, 1:1 through `seismogram_parameters_id`: `iccs_cc` (written whenever an ICCS instance is built), `mccc_error`, `mccc_cc_mean`, `mccc_cc_std`, `mccc_refused` (written after MCCC runs)
- **AimbatPhaseQuality**: live quality: `mccc_rmse` (written after MCCC runs)
- **AimbatSnapshot**: point-in-time container of a phase; holds parameter and quality snapshots for its members, matched to live records by phase and `seismogram_id` (no foreign key)
- Every write of a table model in `src` goes through `model_validate` (table models skip validation in `__init__`); an AST test fails on a direct constructor call
- **SAPandasTimestamp / SAPandasTimedelta** in `types/_sqlalchemy.py`: custom SQLAlchemy type decorators storing pandas timestamps as UTC datetimes and timedeltas as nanosecond integers

### Quality validity

- Each parameter declares what it affects through a `ParameterSpec` in `models/_parameters.py` (stack, MCCC, or bookkeeping).
- Quality values are stored with a fingerprint of the inputs they were computed from: `AimbatSeismogramQuality.iccs_fingerprint` and `AimbatPhaseQuality.mccc_fingerprint`. Digests are computed per phase and include each member's effective pick (refined pick, else initial pick).
- `core/_validity.py` computes the current digests. A stored value counts only while its fingerprint matches; a `Validity` object, built once per command, is passed to every reader of quality values.
- Nothing nulls stale values. There are no database triggers; a parameter or initial pick change simply makes the old fingerprint stop matching.
- Snapshots freeze only quality that is valid when taken, with its fingerprints, so snapshot readers show frozen values as they are. A rollback restores parameters, member state and quality together, and validity judges the restored values like any other. Quality is never restored outside a rollback.
- MCCC membership is stored explicitly (`AimbatPhaseQuality.mccc_members`), not inferred from `select`, since MCCC can be run with `--all`. A member's MCCC values count only if it is one of them (`Validity.mccc_member`).
- The raw quality columns may hold stale values. API users read quality through `dump_seismogram_parameter_table(from_read_model=True)`, `dump_phase_quality_table` or `get_phase_quality`; `tests/unit/test_quality_reads.py` fails on an unchecked read in `src`.
- `tests/integration/core/test_validity_dependencies.py` checks the specs against ICCS and MCCC; a new parameter needs a case there.

### Configuration

Settings live in `_config.py` as a `pydantic-settings` class. All settings can be overridden via environment variables prefixed with `AIMBAT_` (e.g. `AIMBAT_LOG_LEVEL=DEBUG`) or a `.env` file. The default project file is `aimbat.db` in the current directory.

## Key Conventions

### Testing

- **Each test gets a fresh in-memory SQLite database** via the `engine` fixture in `tests/conftest.py`; never share state between tests
- Override a setting with `monkeypatch.setattr(aimbat.settings, "<name>", value)`
- `loaded_engine` / `loaded_session` give a project with the multi-event test data already ingested (built once per worker and copied)
- Test data come from testkit (`testkit.fixtures`), including two-phase and three-component events; use `tmp_path_factory` copies to avoid mutating them
- Mirror `src/aimbat/` directory structure under `tests/` (e.g. `tests/unit/core/`, `tests/unit/models/`)
- Tests run in parallel with pytest-xdist; subprocess-based functional tests are marked `slow`
- Most rules of an operation are tested against its `core` function. `tests/integration/actions/` covers what an action adds: one transaction per call, all-or-nothing handling of ID lists, and results that remain usable after the session closes. CLI tests cover argument parsing and the wiring to the action or read behind each command, not the behaviour itself

### CLI Pattern

Each CLI module in `_cli/` creates a Cyclopts `App` instance and registers it with the root app in `app.py`. Commands that write call one `aimbat.actions` function. Commands that only read may open a `Session` from `aimbat.db.engine` and call `core/` directly. Interfaces never commit.

### Migrations

`_migrations/` holds a single Alembic baseline, regenerated rather than migrated until v2. `tests/integration/core/test_migrations.py` compares tables, columns, foreign keys, unique and check constraints, and indexes between `create_project()` and the migration chain. Autogenerate sees a column rename as a drop and an add; replace it with `op.alter_column`, and check for the same column on the matching `*Snapshot` table.

### Custom Types

- Use `PydanticTimestamp` / `PydanticTimedelta` (from `aimbat.types`) for pandas-compatible time fields in models
- Use `PydanticNegativeTimedelta` / `PydanticPositiveTimedelta` for constrained sign validation
- Use `SAPandasTimestamp` / `SAPandasTimedelta` as the `sa_type` in SQLModel fields

## Code Style and Standards

### General Principles

- Write clean, readable, and maintainable code
- Write self-documenting code with clear variable and function names
- Suggest improvements to code style, efficiency, and readability in pull
  request reviews

### PEP 8 Compliance

- Follow [PEP 8](https://peps.python.org/pep-0008/) style guide for all Python code
- Use 4 spaces for indentation (no tabs)
- Maximum line length: 88 characters
- Use blank lines to separate functions and classes
- Imports should be grouped: standard library, third-party, local

### Code Formatting

- All code must pass **Ruff** formatting and linting
  - Target Python versions: 3.13, 3.14, 3.15
  - Line length: 88 characters
  - Run `ruff format .` before committing (replaces black)
  - Run `ruff check --fix .` to auto-fix linting issues

### Language

- Use **British English** spelling in all:
  - Comments
  - Docstrings
  - Variable names
  - Documentation
  - Error messages
- Examples:
  - `colour` not `color`
  - `normalise` not `normalize`
  - `initialise` not `initialize`
  - `behaviour` not `behavior`
  - `centre` not `center`

### Documentation Style

#### Docstrings

- Use **Google Style** docstrings for all public functions, classes, and methods
- Don't add the args and return types in the docstring if they are already specified in the type hints.
- Format:

  ```python
  def function_name(param1: type1, param2: type2) -> return_type:
      """Brief one-line description.

      Longer description if needed, explaining the purpose and behaviour
      of the function in more detail.

      Args:
          param1: Description of param1.
          param2: Description of param2.
              Multi-line descriptions should be indented.

      Returns:
          Description of the return value.

      Raises:
          ErrorType: Description of when this error is raised.

      Examples:
          >>> function_name(value1, value2)
          expected_output
      """
  ```

#### Type Hints

- Use type hints for all function parameters and return values
- Use modern Python type syntax (Python 3.13+):
  - `list[str]` not `List[str]`
  - `dict[str, int]` not `Dict[str, int]`
  - `type1 | type2` not `Union[type1, type2]`
  - `type | None` not `Optional[type]`

### Testing

- Write tests for all new functionality
- Use pytest framework
- Tests should be in the `tests/` directory
- Use descriptive test names: `test_function_does_expected_behaviour`
- Try to mirror the directory structure of `src/aimbat/` in `tests/`

### Commit Messages

- Use clear, descriptive commit messages
- Follow conventional commits format
- Use British English spelling

## Review Priorities

- Take the above Code Style and Standards into account when reviewing pull requests
- Suggest improvements to code style, efficiency, documentation, and testing
- Suggest improvements to variable names, function names, and overall code readability
- Suggest newer syntax features where appropriate
- Check spelling
- Check if docstrings in existing code follow Google style and suggest improvements if needed

## Project-Specific Guidelines

### Seismology Domain

- Follow seismological conventions for variable names
- Use proper units and document them
- Maintain scientific accuracy in all calculations

### Dependencies

- Minimum Python version: 3.13, maximum 3.15
- Core dependencies: pysmo, sqlmodel, numpy, scipy, matplotlib
- Keep dependencies up to date

### File Organisation

- Source code in `src/aimbat/`
- Tests in `tests/`
- Documentation in `docs/`
- Use appropriate module structure

## Before Committing

1. Run `ruff format .` to format code
2. Run `ruff check --fix .` to check and fix linting issues
3. Run tests with `make tests` (includes mypy + pytest)
4. Check British English spelling
5. Ensure docstrings follow Google style
