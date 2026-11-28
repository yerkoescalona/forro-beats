# Logging Mixxx's own changes (optional)

```powershell
forro-beats mixxx-triggers install
forro-beats mixxx-triggers status
forro-beats mixxx-triggers remove
```

`install` adds SQLite triggers to the library that record what Mixxx itself changes: tracks added,
removed, hidden or unhidden, files moved, and grids changed (by analysis or by hand). Each change becomes
a row in a `forro_events` table (time, track, kind). forro-beats' own writes are not recorded there; they
have their change logs. Like every write, `install` and `remove` refuse while Mixxx is running and make
a backup first. `remove --drop-tables` also deletes the recorded events.

**Remove the triggers before upgrading Mixxx.** A new Mixxx version may change its tables on first start,
and SQLite refuses some of those changes while a trigger refers to the columns involved, so the upgrade
could fail. Install them again after the upgrade. `forro doctor` warns while they are installed, and
reports a blocking problem if the triggers are there but their `forro_events` table is not (then every
Mixxx change they fire on fails): run `mixxx-triggers remove` at once.
