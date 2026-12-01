# Quality metric validity

A quality metric in AIMBAT belongs to the parameters and picks it was computed
from, not to the ICCS or MCCC run that computed it. A run only determines the
value for the inputs current at that time. The value is stored together with a
fingerprint of those inputs, and is reported only while the fingerprint matches
the current inputs.

Changing a parameter or a pick therefore clears no stored values. A value that
no longer matches is reported as absent, whether in a table, an export or a
plot, and is not frozen in a snapshot. Setting the parameter back to its
earlier value, before the metric has been recomputed, makes the stored value
valid again without a new run.

The metrics themselves are described in
[Quality assessment](../usage/quality.md).

## Digests and fingerprints

The `iccs_cc` of a member depends on the inputs that shape the ICCS stack of its
phase. These are parameters of the phase, of every selected member, and of the
member itself. The MCCC results depend on the phase parameters that shape the
stack or the inversion, and on the parameters of each member that took part in
the run. Both also depend on which members have an initial pick: each of them is
part of the ICCS instance, selected or not, and the instance resamples all of
them to the finest sampling interval among them.

The pick of a member enters these inputs as its effective pick. That is the
refined pick if it is set, otherwise the initial pick. A change of an initial
pick therefore affects the results only while the member has no refined pick. A
member without an initial pick is not processed, so it has no seismogram CC
digest and its stored `iccs_cc` is never valid.

Which parameter is an input to which result is declared once, on each parameter
field, with `ParameterSpec` in `aimbat.models._parameters`. The digests are
computed from these declarations, so a new parameter needs no other change to be
tracked.

A digest is a SHA-256 hash of input values as the database stores them. Five
digests are computed per phase:

| Digest        | Covers                                                                                                                                                 | Used for                                                                               |
| :------------ | :----------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------- |
| Stack         | Phase parameters that are inputs to the stack, the stack inputs of each selected member with an initial pick, and which members have an initial pick. | Seismogram CC digest                                                                   |
| Seismogram CC | The stack digest, and the stack inputs of one member.                                                                                                  | `iccs_fingerprint`                                                                     |
| MCCC          | Phase parameters that are inputs to MCCC, the MCCC inputs of each member in the run, and which members have an initial pick.                          | `mccc_fingerprint`                                                                     |
| Instance      | Every seismogram CC digest of the phase.                                                                                                               | Staleness of a cached ICCS instance, which is rebuilt once it differs                  |
| Tracked       | Every parameter of the phase and its members, and the initial pick of each member.                                                                     | Detection by the TUI of any parameter change, which causes a repaint without a rebuild |

A fingerprint is the digest that was current when a value was computed, stored
together with the value. Checking a value compares its fingerprint with the
digest computed from the current inputs:

- Building an ICCS instance, or running ICCS, writes each member's `iccs_cc`
    together with its seismogram CC digest (`iccs_fingerprint`).
- Running MCCC writes the results together with their MCCC digest
    (`mccc_fingerprint`) and the IDs of the members that took part
    (`mccc_members`). Membership is recorded because MCCC can include deselected
    members, so `select` does not indicate which members took part.
- Code that reads quality values builds one [`Validity`][aimbat.core.Validity]
    per command. It computes the current digests of every phase involved in one
    pass and compares them with the stored fingerprints.

The digests and their encoding are defined in `aimbat.core._validity`.

## What a change leaves out of date

| Change                                           | `iccs_cc` out of date for       | MCCC results out of date  |
| :----------------------------------------------- | :------------------------------ | :------------------------ |
| Phase parameter that shapes the stack            | All members of the phase        | Yes                       |
| Phase parameter of the MCCC inversion only       | None                            | Yes                       |
| Phase parameter that is an input to neither      | None                            | No                        |
| Pick or polarity of a member, member selected    | All members of the phase        | If it was in the run      |
| Pick or polarity of a member, member deselected  | This member only                | If it was in the run      |
| Selection of a member (either direction)         | All members of the phase        | No                        |
| Member deleted, or its initial pick deleted      | All, if it had an initial pick  | If it had an initial pick |
| Member added, or an initial pick added to one    | All, if it has an initial pick  | If it has an initial pick |

A pick here is the effective pick, so an initial pick change counts only for a
member without a refined pick. A change in one phase leaves the quality of every
other phase as it is, including the other phases of the same seismograms.

`tests/integration/core/test_validity_rules.py` holds the rules for changed
parameters and initial picks as tables and checks them for every parameter.

## Snapshots

A snapshot freezes the quality of its phase and members that is valid when it is
taken, together with its fingerprints. Out-of-date values are not frozen, so
the frozen quality is shown as it is. Rolling back restores the parameters, the
processing state of the members and the quality together. The restored values,
like any others, are valid while their fingerprints match the current inputs. Initial
picks are not frozen, so a restored value computed from an initial pick that has
changed since is reported as absent. A frozen empty value clears the live one,
and a member added after the snapshot keeps its live values.

Quality is never restored from a snapshot outside a rollback.

## Reading quality values

Validity is judged when a value is read, so the stored columns are only
meaningful through AIMBAT's readers: the read models, the dump functions and
`get_phase_quality`. A query that reads the columns directly, through the models
or the project file, also returns values that no longer apply.
`tests/unit/test_quality_reads.py` fails on any read of a quality column outside
the functions that check validity or read snapshot rows.

## Alternatives not taken

Each of these keeps stored values valid at rest instead of judging them on read:

- **Database triggers that clear values.** They tie the project to SQLite, and
    a missing trigger leaves an out-of-date value looking valid. Member
    insertions, deletions and initial picks each need triggers of their own.
- **Input versions referenced by foreign key.** Matching the rules per result
    needs a version per digest, and returning to earlier inputs needs
    content-addressed versions, which are hashes again. Every edit also writes
    a row of input history.
- **Clearing calls in the write functions.** Changes made directly through the
    models, cascading deletes, bulk statements and migrations bypass them, and a
    missing call leaves an out-of-date value looking valid.
- **A session listener that compares fingerprints on flush.** It needs a digest
    read that does not flush, expiry of loaded quality records, phase lookups
    for deletes cascaded by the database and a separate pass after migrations.
    An input it does not map leaves an out-of-date value looking valid.

With judgement on read, a parameter that is declared as an input is covered
everywhere. `tests/integration/core/test_validity_dependencies.py` changes each
input and fails if ICCS or MCCC results change while their digest does not, so
an input left out of a declaration is caught.

## Encoding and the database

The digests hash input values in the form SQLite stores them, such as booleans
as 0 or 1 and timestamps as text. Storing projects in another database (see
[Project](../usage/project.md)) would need a step that brings values to one
form before hashing, and a new `ENCODING_VERSION`.
