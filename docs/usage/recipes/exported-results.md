### Working with exported results

`aimbat snapshot results <SNAPSHOT_ID>` prints a JSON document. Its
top level holds the event and phase metadata (`event_time`, `event_latitude`,
`event_longitude`, `phase_name`, `phase_component`, and the global
`mccc_rmse`), and a `seismograms` array with one entry per member. Each entry
has `name`, `select`, the `refined_pick`, `iccs_cc`, and, once MCCC has run,
`mccc_error`. MCCC fields
are `null` in a snapshot taken before MCCC ran. Full field reference:
[Exporting Results](../results.md#output-format).

#### Filtering with `jq`

Selected seismograms only:

```bash
aimbat snapshot results <SNAPSHOT_ID> | \
    jq '[.seismograms[] | select(.select == true)]'
```

Stations where MCCC timing error is below 0.05 s:

```bash
aimbat snapshot results <SNAPSHOT_ID> | \
    jq '[.seismograms[] | select(.mccc_error != null and .mccc_error < 0.05)]'
```

Station names and pick times as CSV:

```bash
aimbat snapshot results <SNAPSHOT_ID> | \
    jq -r '.seismograms[] | [.name, .refined_pick] | @csv'
```

#### Python

```python
import json

with open("results.json") as f:
    data = json.load(f)

print(f"Event: {data['event_time']}  ({data['event_latitude']}, {data['event_longitude']})")
print(f"Phase: {data['phase_name']} ({data['phase_component']})")
print(f"MCCC RMSE: {data['mccc_rmse']} s")

for seis in data["seismograms"]:
    if seis["select"]:
        print(f"  {seis['name']:12s}  pick={seis['refined_pick']}  err={seis['mccc_error']}")
```
