# Quality metric validity

A quality metric in AIMBAT belongs to the parameters and picks it was computed
from, not to the ICCS or MCCC run that computed it. A run only determines the
value for the inputs current at that time. The value is stored together with a
fingerprint of those inputs, and is reported only while the fingerprint matches
the current inputs.

Changing a parameter or a pick therefore clears no stored values. A value that
no longer matches is reported as absent, whether in a table, an export, a plot
or a snapshot. Setting the parameter back to its earlier value, before the
metric has been recomputed, makes the stored value valid again without a new
run.

The metrics themselves are described in
[Quality assessment](../usage/quality.md).

## Digests and fingerprints

The `iccs_cc` of a member depends on the inputs that shape the ICCS stack of its
phase. These are parameters of the phase, of every selected member, and of the
member itself. The MCCC results depend on the phase parameters that shape the
stack or the inversion, and on the parameters of each member that took part in
the run.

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

| Digest        | Covers                                                                                                            | Used for                                                                               |
| :------------ | :---------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------- |
| Stack         | Phase parameters that are inputs to the stack, and the stack inputs of each selected member with an initial pick. | Seismogram CC digest                                                                   |
| Seismogram CC | The stack digest, and the stack inputs of one member.                                                             | `iccs_fingerprint`                                                                     |
| MCCC          | Phase parameters that are inputs to MCCC, and the MCCC inputs of each member in the run.                          | `mccc_fingerprint`                                                                     |
| Instance      | Every seismogram CC digest of the phase.                                                                          | Staleness of a cached ICCS instance, which is rebuilt once it differs                  |
| Tracked       | Every parameter of the phase and its members that is not bookkeeping, and the initial pick of each member.        | Detection by the TUI of any parameter change, which causes a repaint without a rebuild |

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

| Change                                          | `iccs_cc` out of date for | MCCC results out of date |
| :---------------------------------------------- | :------------------------ | :----------------------- |
| Phase parameter that shapes the stack           | All members of the phase  | Yes                      |
| Phase parameter of the MCCC inversion only      | None                      | Yes                      |
| Phase parameter that is an input to neither     | None                      | No                       |
| Pick or polarity of a member, member selected   | All members of the phase  | If it was in the run     |
| Pick or polarity of a member, member deselected | This member only          | If it was in the run     |
| Selection of a member (either direction)        | All members of the phase  | No                       |
| Member deleted                                  | All, if it was selected   | If it was in the run     |
| Selected member added                           | All members of the phase  | No                       |

A pick here is the effective pick, so an initial pick change counts only for a
member without a refined pick. A change in one phase leaves the quality of every
other phase as it is, including the other phases of the same seismograms.

`tests/integration/core/test_validity_rules.py` holds these rules as tables and
checks them for every parameter and for initial picks.

## Snapshots

A snapshot freezes all quality of its phase and members, valid or not, together
with its fingerprints. Rolling back restores the parameters, the processing
state of the members and the quality together. The restored values, like any
others, are valid while their fingerprints match the current inputs. Initial
picks are not frozen, so a restored value computed from an initial pick that has
changed since is reported as absent. A frozen empty value clears the live one,
and a member added after the snapshot keeps its live values.

Quality is never restored from a snapshot outside a rollback.
