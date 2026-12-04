### Deduplicating events

Import reuses a station by its network and station codes, and a sensor by its
station and location code, so importing the same station from several sources
never creates duplicate records.

Events are a different story. Import reuses an existing event on an exact
origin-time match, or when the gap is within `event_duplicate_tolerance`
(default 0.1 s). A larger gap is either refused (the "ambiguous gap" band) or,
beyond `event_duplicate_raise_tolerance`, creates a separate `AimbatEvent`
record. When two data sources report the same earthquake with times that differ
by more than that, they end up as separate records. The script below detects
such near-duplicates and keeps the record with the most seismograms. A
seismogram never changes its event, so the seismograms of each other record are
deleted with it and their data sources added again, linked to the kept record.
The phases and snapshots of the deleted records go with them, so the script is
run before any processing.

```python
--8<-- "docs/snippets/api_deduplicate.py"
```
