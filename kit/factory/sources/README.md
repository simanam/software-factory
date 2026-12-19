# Ticket sources

A source is anything outside the factory that reports problems: an error tracker, a log stream, an issue tracker, a feedback inbox, a paste. Each source is one markdown file here. `/factory intake <name>` reads the file, fetches, and hands the raw result to the triager. Intake files backlog items; it never starts a job.

## Add a source
Copy `_template.md` to `<name>.md` and fill it in. Nothing else changes: no code, no config.

## The contract every source keeps
- **Read-only.** A fetch never changes the source: no resolving, assigning, deleting or acknowledging.
- **Coverage is honest.** The raw file starts with `COVERAGE: read <n> | empty | unavailable | truncated`. An unreachable source is `unavailable`, never `empty`.
- **Secrets by name.** A source names the environment variable it needs. The fetch reads it from the environment; nothing prints it or writes it to a file.
- **Stable fingerprints.** The same problem must get the same fingerprint every time, so it is filed once and counted after that.
- **Raw stays local.** Raw files land in `factory/inbox/raw/`, which is gitignored: they can hold customer data. Only the triager's redacted file is meant for reading.
