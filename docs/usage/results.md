# Exporting results

## Overview

Any snapshot exports as a structured JSON document with
`aimbat snapshot results`. It carries what is needed to identify the snapshot,
its event and its phase, the refined pick of each member, ICCS correlation
coefficients, and, if MCCC has run, formal timing standard errors. One export
covers one phase.

MCCC is not required. ICCS picks alone suffice for many workflows. The format is
the same either way; MCCC fields are `null` in a snapshot that predates any MCCC
run.

## Running the export

=== "CLI"

    ```bash
    aimbat snapshot results <SNAPSHOT_ID>                    # print to stdout
    aimbat snapshot results <SNAPSHOT_ID> --output out.json  # save to file
    ```

=== "Shell"

    ```bash
    snapshot results <SNAPSHOT_ID>
    snapshot results <SNAPSHOT_ID> --output out.json
    ```

=== "TUI"

    Press `Enter` on a snapshot row in the **Snapshots** tab and choose **Save
    results to JSON**. A file-picker dialog opens. The suggested filename is
    `results_<short_id>.json`.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.core import dump_snapshot_results

    with Session(engine) as session:
        results = dump_snapshot_results(session, snapshot_id)
    ```

    `results` is the same dict the CLI serialises to JSON. Pass `by_alias=True` for
    the camelCase field names `--alias` produces.

The CLI and shell commands accept `--alias` to use camelCase field names (e.g.
`snapshotId`, `eventTime`, `mcccRmse`).

## Output format

The output is a JSON object with two parts: an envelope containing event- and
phase-level information, and a `seismograms` list with one entry per member.

```json
{
  "snapshot_id": "f3841eac-9bd5-4d90-81ba-e8c137c60bb6",
  "snapshot_time": "2026-11-29T20:34:27.002701Z",
  "snapshot_comment": "post-MCCC",
  "event_id": "f8fcdf52-8fbc-4502-b325-f34e808ff8da",
  "event_time": "2017-11-12T18:18:17.180000Z",
  "event_latitude": 34.9109,
  "event_longitude": 45.9592,
  "event_depth": 19000.0,
  "phase_name": "P",
  "phase_component": "Z",
  "mccc_rmse": 0.034650451,
  "seismograms": [
    {
      "seismogram_id": "05f08c50-5f5b-4d9b-8d26-4674dcbfda9c",
      "name": "AK.EYAK",
      "channel": "BHZ",
      "select": true,
      "flip": false,
      "refined_pick": "2017-11-12T18:30:46.665940Z",
      "iccs_cc": 0.9384222940529412,
      "mccc_cc_mean": 0.8927500315849799,
      "mccc_cc_std": 0.04716033615386868,
      "mccc_error": 0.0076184,
      "mccc_refused": false
    }
  ]
}
```

### Envelope fields

Event- and phase-level information appears once in the envelope, rather than
being repeated on every member row.

| Field              | Type           | Always present | Description                                      |
| ------------------ | -------------- | :------------: | ------------------------------------------------ |
| `snapshot_id`      | UUID string    |      Yes       | Snapshot this export came from                   |
| `snapshot_time`    | ISO 8601       |      Yes       | When the snapshot was taken                      |
| `snapshot_comment` | string \| null |      Yes       | Optional label from snapshot creation            |
| `event_id`         | UUID string    |      Yes       | Event this snapshot belongs to                   |
| `event_time`       | ISO 8601       |      Yes       | Seismic event origin time                        |
| `event_latitude`   | float          |      Yes       | Event latitude (degrees)                         |
| `event_longitude`  | float          |      Yes       | Event longitude (degrees)                        |
| `event_depth`      | float \| null  |      Yes       | Event depth in metres, null if not recorded      |
| `phase_name`       | string         |      Yes       | Name of the phase (e.g. `P`)                     |
| `phase_component`  | string         |      Yes       | Component of the phase (e.g. `Z`)                |
| `mccc_rmse`        | float \| null  |      Yes       | Global MCCC RMSE (seconds), null if MCCC not run |
| `seismograms`      | array          |      Yes       | Per-member entries (see below)                   |

### Per-member fields

| Field           | Type             | Always present | Description                                      |
| --------------- | ---------------- | :------------: | ------------------------------------------------ |
| `seismogram_id` | UUID string      |      Yes       | Seismogram record identifier                     |
| `name`          | string           |      Yes       | Station name in `NETWORK.NAME` format            |
| `channel`       | string           |      Yes       | Channel code (e.g. `BHZ`)                        |
| `select`        | bool             |      Yes       | Selection state at snapshot time                 |
| `flip`          | bool             |      Yes       | Whether polarity was flipped at snapshot time    |
| `refined_pick`  | ISO 8601 \| null |      Yes       | Frozen refined pick, null if none was set        |
| `iccs_cc`       | float \| null    |      Yes       | Correlation coefficient with ICCS stack          |
| `mccc_cc_mean`  | float \| null    |      Yes       | Mean pairwise MCCC correlation coefficient       |
| `mccc_cc_std`   | float \| null    |      Yes       | Std of pairwise MCCC correlation coefficients    |
| `mccc_error`    | float \| null    |      Yes       | Formal timing standard error from MCCC (seconds) |
| `mccc_refused`  | bool \| null     |      Yes       | Whether MCCC left the pick unrefined             |

`iccs_cc` is `null` for snapshots taken before the phase was first opened in
AIMBAT. All MCCC fields are `null` for snapshots taken before MCCC was run. A
member deleted since the snapshot was taken is exported with the name
`(deleted)` and an empty channel.

See [Working with exported results](recipes.md#working-with-exported-results)
for `jq` and Python examples of filtering and reading this output.

## ICCS vs MCCC picks

An ICCS-only snapshot has refined picks from the iterative stack alignment. A
post-MCCC snapshot has refined picks from the least-squares pairwise solution
instead. They differ slightly in value and come with formal standard errors in
`mccc_error`.

The MCCC picks are preferable where formal uncertainties matter. An ICCS-only
snapshot is enough where only relative picks are needed.

See [Aligning with ICCS](alignment.md) and [MCCC Alignment](mccc.md) for what
each algorithm produces and when to use it.
