# Snapshots tab

A snapshot is a saved state of the current phase: its parameters (time window,
bandpass filter, minimum CC, MCCC settings), the refined pick and the select
and flip flags of each member, and the quality metrics. A snapshot taken before
a change makes the change easy to undo.

The list shows the snapshots of the current phase only. It is empty until an
event and a phase are selected. Adding a phase takes its first snapshot, and
`n` on the Live data tab takes another.

---

## Contents

### Snapshot list (left)

Each row is one snapshot of the current phase, with its sequence number, time,
optional comment, whether it was taken automatically (by `aimbat phase add`),
its numbers of members, selected and flipped members, and its frozen quality.

### Quality panel (right)

Shows the ICCS CC and MCCC quality metrics of the highlighted snapshot as they
were frozen, for comparing snapshots without restoring them.

### Note (below the quality panel)

A Markdown note for the highlighted snapshot. **Edit** shows the text and
**View** renders it. A note is saved whenever the editor loses focus or the View
tab is selected.

---

## What a snapshot holds

- **Phase parameters**: time window, bandpass filter, minimum CC and the MCCC
  settings.
- **Member state**: the refined pick, `select` and `flip` of every member.
- **Quality metrics**: the ICCS CC of each member and, once MCCC has run, the
  MCCC metrics, frozen with the fingerprints that record which parameters they
  were computed from.

Waveforms and initial picks are not copied. Initial picks are observations of
the data sources, not processing state.

---

## Row actions

Each key runs its action while this table is focused. `Enter` opens the same
actions as a menu. The keys of the two preview actions use the default toggles
(context waveforms on, all members off). The `Enter` menu offers `c` (context
waveforms) and `a` (all members, deselected ones included) before a preview.

| Key | Action | Description |
|-----|--------|-------------|
| `v` | Show details | Show the phase parameters as saved |
| `s` | Preview stack | Plot the ICCS stack built from the snapshot, without changing the database |
| `x` | Preview matrix image | Plot the matrix image built from the snapshot, without changing the database |
| `w` | Save results to JSON | Export the refined picks and quality metrics of the snapshot to a JSON file |
| `b` | Rollback to this snapshot | Restore the snapshot as the live state of the phase, after a confirmation |
| `d` | Delete snapshot | Delete the snapshot. The live state is not affected |

### Rollback

A rollback restores the phase parameters, and the state and quality of each
member recorded in the snapshot. ICCS runs and parameter changes made after the
snapshot are undone. Members added since keep their current values. The
snapshot itself is kept and can be rolled back to again.

The restored quality counts only while it matches the current parameters and
picks. A member without a refined pick in the snapshot starts again from its
current initial pick, so its restored values are out of date if that initial
pick has changed since.

---

## Navigation

| Key | Action |
|-----|--------|
| `j` / `↓` | Move down |
| `k` / `↑` | Move up |
| `h` / `l` | Scroll left / right (wide tables) |
| `g` / `G` | Jump to top / bottom |
| `Enter` | Open the row action menu |

---

## Global key bindings

| Key | Action |
|-----|--------|
| `p` | Select the phase of the selected event |
| `r` | Refresh all panels |
| `c` | Toggle the light and dark colour themes |
| `H` / `L` | Switch tabs |
| `?` | Show this help |
| `q` | Quit |
