# Snapshots

## When to take a snapshot

Before a change that might need undoing:

- after initial alignment looks good, before tightening parameters
- before an experimental configuration (a different window or filter)
- before running MCCC

`aimbat phase add` snapshots the new phase, so a clean baseline with default
parameters already exists. See [Adding a phase](phases.md#adding-a-phase).

!!! tip "Snapshot good parameter combinations — final results are exported from snapshots"

    A promising combination is only exportable once it has been snapshotted, so
    snapshotting one as soon as it looks good works better than waiting until the
    end. It also leaves multiple parameter sets to compare, and a choice of which
    results to keep. See [Exporting Results](results.md).

## What a snapshot captures

A snapshot freezes the processing state of a phase at a point in time:

- the parameters of the phase: time window, bandpass filter, minimum CC, MCCC
    settings
- `refined_pick`, `select`, and `flip` for every member of the phase
- the quality metrics of the phase and its members that are valid when the
    snapshot is taken, with the fingerprints that record which parameters they
    were computed from: ICCS CC per member, and MCCC metrics plus the global
    RMSE once MCCC has run
- whether it was created automatically (`aimbat phase add`) or explicitly

Waveform data and initial picks are not copied. A snapshot records a position in
parameter space, not the data or the observations. Restoring one reconstructs
the exact ICCS state as long as the initial picks of members without a refined
pick are unchanged, because the CC and context seismograms are fully determined
by the raw data, the picks and the parameters.

Each phase keeps its own list of snapshots. A member added after a snapshot has
no entry in it, and keeps its current live state on a rollback. The snapshot's
phase parameters still apply to it.

## Creating a snapshot

=== "CLI"

    ```bash
    aimbat snapshot create --event <ID>                         # no comment
    aimbat snapshot create --event <ID> "after bandpass 1–3Hz"  # with comment
    ```

=== "Shell"

    ```bash
    snapshot create
    snapshot create "after bandpass 1–3Hz"
    ```

=== "TUI"

    Press `n`, optionally enter a comment, and confirm. The snapshot appears in the
    **Snapshots** tab.

=== "API"

    ```python
    from aimbat import actions

    snapshot_id = actions.create_snapshot(phase_id, comment="after bandpass 1–3Hz")
    ```

The comment is optional but helps identify the snapshot later.

## Listing snapshots

=== "CLI"

    ```bash
    aimbat snapshot list --event <ID>
    aimbat snapshot list --event <ID> --phase pP
    ```

=== "Shell"

    ```bash
    snapshot list
    ```

=== "TUI"

    The **Snapshots** tab lists the snapshots of the current phase. Another phase or
    event is selected first to see its snapshots.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.core import get_snapshots

    with Session(engine) as session:
        snapshots = get_snapshots(session, phase_id)  # one phase
        all_snapshots = get_snapshots(session)         # every phase
    ```

The CLI, shell, and TUI table shows the ID, sequence number, timestamp, comment,
the automatic flag, the member, selected and flipped counts, and the frozen
quality. The API returns `AimbatSnapshot` objects.

## Inspecting a snapshot

=== "CLI"

    ```bash
    aimbat snapshot details <SNAPSHOT_ID>          # saved phase parameters
    aimbat snapshot preview <SNAPSHOT_ID>          # stack plot
    aimbat snapshot preview --matrix <SNAPSHOT_ID> # matrix image
    ```

=== "Shell"

    ```bash
    snapshot details <SNAPSHOT_ID>
    snapshot preview <SNAPSHOT_ID>
    snapshot preview --matrix <SNAPSHOT_ID>
    ```

=== "TUI"

    Press `Enter` on a snapshot row for **Show details**, **Preview stack**, or
    **Preview matrix image**. The **context** (`c`) and **all seismograms** (`a`)
    toggles apply.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.core import build_iccs_from_snapshot
    from aimbat.plot import plot_stack

    with Session(engine) as session:
        bound = build_iccs_from_snapshot(session, snapshot_id)
        plot_stack(bound.iccs, context=True, all_seismograms=False, return_fig=False)
    ```

    [`build_iccs_from_snapshot`][aimbat.core.build_iccs_from_snapshot] reads
    waveform data live but uses the snapshot's parameters; it never writes to the
    database.

`details` shows the phase parameters as they were when the snapshot was taken.
`preview` builds the stack from the snapshot's parameters and the current
initial picks without modifying the database.

## Rolling back

Rolling back restores the snapshot's phase parameters, and the processing state
and quality of each member recorded in it, as the current live values. Any ICCS
runs or parameter changes made since are undone. Members added since keep their
current values. The snapshot is not deleted and can be rolled back to again.

=== "CLI"

    ```bash
    aimbat snapshot rollback <SNAPSHOT_ID>
    ```

=== "Shell"

    ```bash
    snapshot rollback <SNAPSHOT_ID>
    ```

=== "TUI"

    Press `Enter` on a snapshot row and choose **Rollback to this snapshot**. A
    confirmation dialog appears first.

=== "API"

    ```python
    from aimbat import actions

    actions.rollback_to_snapshot(snapshot_id)
    ```

The restored quality counts only while it matches the current parameters and
picks, like any other quality value. A member without a refined pick in the
snapshot starts again from its current initial pick. If that initial pick has
changed since the snapshot was taken, the restored values computed from the old
pick are shown as out of date. A member with a refined pick in the snapshot is
not affected by a changed initial pick.

A snapshot taken while quality values were out of date holds no values for
them. Rolling back to it clears those values, and setting the same parameters
again later does not bring them back. A new ICCS or MCCC run computes them
afresh.

## Deleting a snapshot

=== "CLI"

    ```bash
    aimbat snapshot delete <SNAPSHOT_ID>
    ```

=== "Shell"

    ```bash
    snapshot delete <SNAPSHOT_ID>
    ```

=== "TUI"

    Press `Enter` on a snapshot row and choose **Delete snapshot**.

=== "API"

    ```python
    from aimbat import actions

    actions.delete_snapshots([snapshot_id])
    ```

Deletion is permanent.

## Quality statistics

A summary of quality metrics across all of a phase's snapshots, without opening
each one:

=== "CLI"

    ```bash
    aimbat snapshot quality list --event <ID>
    aimbat snapshot quality dump              # raw JSON
    ```

=== "Shell"

    ```bash
    snapshot quality list
    snapshot quality dump
    ```

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.core import dump_snapshot_quality_table

    with Session(engine) as session:
        stats = dump_snapshot_quality_table(session, phase_id=phase_id)  # one phase
        all_stats = dump_snapshot_quality_table(session)                 # every phase
    ```

All three surface per-snapshot aggregated ICCS CC and, where MCCC has run, its
metrics (mean, SEM) and the global RMSE, making it easy to compare quality
across snapshots. The CLI and shell render a table; the API returns the same
fields as a list of dicts.
