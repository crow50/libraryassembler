# Restoring a backup

**Restore from the command line, before the first start.** Do not make a new admin on the first-run setup page on top of a restored library: the restored database already has its members, and the setup page is not there once an admin exists.

This is decided (spec #69 section 4.2 and [ADR 0006](adr/0006-settings-in-one-place-secrets-in-the-database.md)); the steps are not written yet, because the backup command they restore from belongs to slice 2.

What a backup is, as decided: a consistent copy of the database (SQLite's online backup, taken while the library runs) together with `config.toml` and the session key file. It holds the household's secrets in plain text, so keep it as carefully as the data directory.

When slice 2 builds the `backup` command, this page gets the exact restore steps, including pointing a root at a new path without moving files when the library's folders are mounted somewhere else on the new machine.
