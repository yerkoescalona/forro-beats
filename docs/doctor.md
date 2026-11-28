# Check the setup: `forro doctor`

```powershell
forro doctor
```

It only reads. It reports the OS, Python and SQLite versions, the Mixxx installs it finds and their
versions, and each Mixxx library it finds: schema version, journal mode, track count, which programs
have it open, and whether forro-beats may write to it, with the reasons if not. `--db PATH` or
`--target NAME` picks the library to check; `--json report.json` also saves the report. Exit code 0 means
all fine, 1 warnings only (for example: Mixxx is open, or a Mixxx version whose grid timing was not
checked), 2 a problem that blocks writing to the default library.

Writes are refused while Mixxx (or any program, on Linux) has the library open, and for a library
whose Mixxx schema version forro-beats does not know (it knows 39, Mixxx 2.5). After checking that a
newer schema did not change the tables it writes, allow it with `--allow-schema N`.
