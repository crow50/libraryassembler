---
status: accepted
---

# Each setting lives in one place; secrets are stored in the database

Startup configuration lives in a config file the library writes once and never rewrites. Every household setting lives in the database and is edited through the UI. Secrets (indexer API keys, download-client passwords, the Hardcover token, notification credentials) are stored in the database in plain text and protected by file permissions. They are write-only in the UI.

## Decisions

- **Startup configuration is a `config.toml` at the root of the data directory.** It holds the database URL, listen address and port, log level, and the base URL / sub-path if remote access needs one. On first start the library writes every key with its default spelled out, so behaviour never depends on defaults in code. The library never rewrites the file, and the UI shows it read-only. If the file is malformed or has an unknown key, the library refuses to start and names the problem.
- **One environment variable or CLI flag says where the file is, and nothing else.** `LIBRARYASSEMBLER_HOME` (or its flag) locates the data directory and so the file. No environment variable overrides a value in the file.
- **Household settings live only in the database.** Nothing outside the database overrides them, so there is no precedence rule: no two places can disagree.
- **Secrets are stored in plain text in the database.** The library creates the data directory, database, config file and key file owner-only, and warns at startup if any is readable by others. The docs say plainly that whoever can read the data directory can read the secrets. The same applies to a password inside the database URL in `config.toml`.
- **Secrets are write-only in the UI.** A page shows "set" or "not set" with a field to replace or clear the secret. "Test connection" uses the stored value when the field is left blank. Secrets never appear in logs, error pages or provenance. The one exception is the first-run setup code (#41): until the first admin exists, the library prints it to the console (standard output) on each start, never to its log file. Under Docker the console ends up in the container's logs, which is accepted because the code is single-use and stops working once the first admin exists. A backup does contain them, so it needs the same care as the data directory.
- **The session signing key is generated once** on first start into its own owner-only file in the data directory, so a restart no longer signs everyone out. `SECRET_KEY` from the environment stays an optional override for that key alone.
- **Settings changes are recorded on the provenance spine** (who, when, old value → new value). For a secret, only "changed by X at T" is recorded, never the value. There is no generic undo for settings: History shows the old value and the household sets it back by hand. Changes that move files (roots, templates) already go through the bulk preview and are journaled and undoable there.
- **Backup is one routine, run three ways: the CLI command, a button in Settings, and a schedule.** `backup` writes a consistent copy of the database (SQLite online backup) together with `config.toml` and the key file while the library runs. Settings > System has "Back up now" and an optional schedule (off, daily or weekly, keeping the newest N, 7 by default) that run the same routine (amended 2026-12-28, #267). Backups go to a backup folder that is a household setting, by default `backups` inside the data directory; the page suggests a folder on another disk. Only admins can start a backup or change these settings, and each backup is recorded on the provenance spine. A scheduled backup that fails sends a notification and shows on the System page. A backup is never downloadable through the browser, the API or MCP, since it holds every secret. On PostgreSQL the button and the schedule copy `config.toml` and the key and say to use the database's own dump tool, as the command does. Restore stays a command-line step before the first start, because a running library cannot safely replace its own database; the page says how. Restore is documented. That single backup also covers moving to another machine. There is no settings-only export in v1.

## Considered Options

- **Environment variables for startup configuration** (Docker-friendly, as in the arr tools' container images). Rejected by the household in favour of determinism: one file, fully written out, is the only source.
- **Environment variables overriding the file or household settings.** Rejected: a value shown in the UI or the file could be silently replaced by something else.
- **Encrypting secrets with a key file in the data directory.** Rejected as theatre: anyone who can read the database can read the key next to it.
- **Encrypting with a key supplied through the environment.** Rejected: one more thing to lose, and losing it leaves backups unreadable.
- **Secrets only through the environment or files.** Rejected: it contradicts one home per setting and connections set up in the UI.
- **Backup only from the CLI and a host scheduler** (cron, a systemd timer, the container's). The first choice, replaced on 2026-12-28 (#267): the household wanted a backup to be one press away and scheduled without setting anything up on the host.
- **Restore from the browser.** Rejected: a running library would have to replace its own database and key, and an upload of a backup would carry every secret through the browser.
- **A settings-only export.** Rejected for v1: the database holds the journal and provenance, kept forever, so restoring settings alone gives a half-restored library.

## Consequences

- Sonarr, Radarr and Prowlarr also keep keys in plain text in their database. A household moving from them meets the same model.
- Docker users mount the data directory and edit `config.toml` rather than setting environment variables. The image docs need to say so.
- A restore onto a machine where library roots are mounted at different paths needs a way to point a root at its new path without moving files. That belongs to the settings inventory.
