# Quality assessment

AIMBAT records statistical metrics for judging how reliable the arrival-time
picks are, from two sources:

- **ICCS CC.** Recorded whenever an ICCS instance is created, which happens the
    first time any ICCS-consuming command (`align`, `shell`, `tool`, `plot`, or
    the TUI) touches the phase. No explicit step.
- **MCCC metrics.** Recorded only when MCCC is run.

Both belong to a phase, and each member has its own values in each of its
phases. Both are captured in snapshots and shown in the phase and member views:

```bash
aimbat phase quality list <ID>                # the phases of one event
aimbat phase quality list all                 # every event
aimbat seismogram parameter list --event <ID> # the members of one phase
```

`--phase` and `--component` select the phase, as described in
[Selecting an Event and Phase](event-selection.md#cli-and-shell). The TUI shows
the same values in its **Live data** tab.

A stored value counts only while the parameters and picks it was computed from
are unchanged. The pick of a member is its refined pick, or its initial pick
while it has no refined pick, so a changed initial pick matters only for a
member without a refined pick. After a change a value is shown as missing until
it is computed again, by the next ICCS-consuming command for ICCS CC and the
next MCCC run for the MCCC metrics.

## ICCS cross-correlation

For every member, AIMBAT records the Pearson cross-correlation coefficient
between it and the current ICCS stack as `iccs_cc`.

- **What it shows.** How closely the waveform matches the array stack under the
    current window and filter. This is the value the autoselect threshold
    (`min_cc`) is compared against.
- **How to read it.** Near 1.0 means high similarity to the stack. Near zero or
    negative suggests misalignment, poor signal-to-noise, or an unflipped
    polarity.

Because it is computed automatically, `iccs_cc` is available for every phase
opened in the session and for any snapshot taken after the phase was first
opened. It does not need an MCCC run.

## MCCC metrics

Computed for every participating member when MCCC runs.

### CC mean

The mean of all pairwise cross-correlation coefficients involving a seismogram.

- **What it shows.** How similar a station's waveform is to the rest of the
    array; a proxy for signal-to-noise.
- **How to read it.** Near 1.0 is high similarity. Below about 0.6 often points
    to a noisy site or an instrument problem.

### CC standard deviation

The standard deviation of those same pairwise coefficients.

- **What it shows.** Whether the waveform matches the whole array consistently,
    or only part of it.
- **How to read it.** A high value means the shape changes as it crosses the
    array, often from strong site effects or complex structure.

### Timing error

The formal standard error of the arrival-time estimate, from the covariance
matrix of the least-squares inversion.

- **What it shows.** How stable the station's timing is, given the array
    geometry and the correlation quality.
- **How to read it.** The main quality-control metric. High values suggest
    inconsistent relative delays, often from cycle skipping or severe noise.

### Global RMSE

A single root-mean-square residual for the whole phase.

- **What it shows.** How tightly the inversion fits the array as a whole.
- **How to read it.** A high value suggests the array is too large or too sparse
    to be one coherent arrival, for example when the wavefront is distorted by a
    major tectonic boundary.

## Quick reference

`iccs_cc`, CC mean, and timing error together support triage:

| ICCS CC | CC mean | Timing error | Reading                   | Action                              |
| :------ | :------ | :----------- | :------------------------ | :---------------------------------- |
| High    | High    | Low          | Reliable pick             | Keep                                |
| High    | High    | High         | Likely cycle skip         | Re-pick by hand or discard          |
| High    | Low     | Low          | Noisy site, stable timing | Keep with caution                   |
| Low     | —       | —            | Poor waveform similarity  | Review window or filter, or discard |
| —       | Low     | High         | Poor data quality         | Discard the seismogram              |

## Aggregated statistics

The TUI's quality panel and the CLI's quality tables
(`aimbat phase quality list <ID>`, `aimbat snapshot quality list --event <ID>`)
also show aggregates across the members of a phase. The aggregates include the
standard error of the mean.

## Which metrics a snapshot shows

- Rolling back to a snapshot restores its quality metrics along with its
    parameters, so the quality view matches that parameter state with no MCCC
    re-run. See [Rolling back](snapshots.md#rolling-back).
- An MCCC run in the default mode stores metrics for `select = True` members
    only; `--all` stores them for every member. The view always reports the most
    recent MCCC run, so a deselected member shows MCCC data only if the last run
    used `--all`.

## Python API

Per-member metrics are stored in `AimbatSeismogramQuality`, one row for each
member of a phase, and accessed via the member's parameters
(`AimbatSeismogramParameters.quality`):

| Attribute      | Description                                                        |
| -------------- | ------------------------------------------------------------------ |
| `iccs_cc`      | ICCS cross-correlation with the stack                              |
| `mccc_cc_mean` | MCCC waveform quality (mean CC across member pairs)                |
| `mccc_cc_std`  | MCCC waveform consistency (std of CC across pairs)                 |
| `mccc_error`   | MCCC timing precision (`pd.Timedelta`, SEM from covariance matrix) |
| `mccc_refused` | Whether MCCC left the pick unrefined                               |

The MCCC global array fit of a phase is stored in `AimbatPhaseQuality` and
accessed via `phase.quality`:

| Attribute   | Description                       |
| ----------- | --------------------------------- |
| `mccc_rmse` | Global array fit (`pd.Timedelta`) |

!!! warning "Stored quality columns"

    The stored columns hold the last value written, including values whose
    parameters or picks have changed since and that no longer apply. Reading
    them through the models or directly from the project file returns those
    values as well. The following return only the values that are valid for
    the current parameters:

    - [`dump_seismogram_parameter_table`][aimbat.core.dump_seismogram_parameter_table]
        with `from_read_model=True`, per member of a phase.
    - [`dump_phase_quality_table`][aimbat.core.dump_phase_quality_table] and
        [`get_phase_quality`][aimbat.core.get_phase_quality], aggregated per
        phase.
    - The CLI quality tables and the TUI.

    A snapshot holds only values that were valid when it was taken, so its
    readers show them as they are.

Once alignment has run across many events, quality metrics accumulate across
stations and events. Aggregating them into DataFrames or per-station and
per-event summaries is covered in
[Quality analysis](recipes.md#quality-analysis).
