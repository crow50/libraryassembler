# Backing up and restoring

A backup is a folder holding three files: the database, `config.toml` and the session key. Restoring is a step on the command line, **before the first start**: it puts those three files into a data directory and starts the library from it.

**A backup holds every secret in plain text**: the indexer and download-client keys, the Hardcover token, the notification addresses, every member's password hash and the session signing key. It is as sensitive as the data directory itself ([ADR 0006](adr/0006-settings-in-one-place-secrets-in-the-database.md)), so keep it somewhere only you can read. The command makes it readable by its owner alone; do not loosen that.

## Make a backup

Three ways, one routine: **Back up now** and a **schedule** (off, daily or weekly, keeping the newest 7 by default) on Settings > System, and the command below. They all write the same folder, `libraryassembler-backup-YYYYMMDD-HHMMSS`, into the backup folder (Settings > System; `backups` inside the data directory unless you chose another, ideally on another disk). A scheduled backup that fails sends a notification and shows on that page. A backup is never offered for download there, in the API or to an agent, because it holds every secret; restoring stays the command-line step below.

```bash
libraryassembler backup /path/to/backups
```

It makes a new folder, `libraryassembler-backup-YYYYMMDD-HHMMSS`, inside the folder you name, and tells you what it holds:

| File | What it is |
|---|---|
| `libraryassembler.db` | A consistent copy of the database (SQLite's online backup). It is checked with SQLite's own integrity check before the command says it is done. |
| `config.toml` | The startup configuration, as it is. |
| `session.key` | The session signing key. With it, a restored library keeps everyone signed in. |

You can run it while the library is running and being used: the copy is a snapshot of one moment, never half of a change. Run it from a scheduler as often as you like; each run is a new folder, and removing old ones is up to you.

The data directory is `$LIBRARYASSEMBLER_HOME`, or the folder `--home` names, or `~/.local/share/libraryassembler`. The command finds it the same way the server does.

### What a backup does not hold

- **Your media files.** The library roots are folders of your own; back those up as you back up any folder. A root's hidden `.libraryassembler` folder (staging, uploads, leftovers, the recycle area) is in the root, not in the backup. A copy of a root includes it ([ADR 0007](adr/0007-working-folders-inside-each-root.md)).
- **On PostgreSQL, the database.** If `database_url` in `config.toml` is a PostgreSQL URL, the command copies `config.toml` and the key and says to use the database's own tool, for example `pg_dump -Fc libraryassembler > libraryassembler.dump`. Keep the dump with the backup folder. The command's exit status is still success: read what it printed.

## Restore a backup

1. **Stop the library**, if it is running on this machine, and do not start it again until the last step. Do not open the first-run setup page and make a new admin on top of a restore: the restored database already has its members, and the setup page is not there once an admin exists.
2. **Choose an empty data directory**: a new folder, or the default `~/.local/share/libraryassembler` if there is nothing in it. Make it for you alone:

   ```bash
   mkdir -m 700 /path/to/data
   ```

3. **Copy the three files into it**, keeping them private:

   ```bash
   install -m 600 libraryassembler-backup-20261222-091500/libraryassembler.db /path/to/data/
   install -m 600 libraryassembler-backup-20261222-091500/config.toml /path/to/data/
   install -m 600 libraryassembler-backup-20261222-091500/session.key /path/to/data/
   ```

   On PostgreSQL, restore the dump into an empty database first (`pg_restore -d libraryassembler libraryassembler.dump`), then copy only `config.toml` and `session.key`.

4. **Check `config.toml`** against the new machine. A SQLite `database_url` that is not an absolute path (the default is `sqlite:///libraryassembler.db`) means "inside the data directory", so it needs no change. An absolute path, `host`, `port` and `base_url` may need to be what they are here. The library roots are household settings and are in the database: if the folders are mounted somewhere else on this machine, the roots need pointing at their new paths without moving anything; that is relocation (slice 11, not built yet), so until then mount them at the same paths.
5. **Start it**, naming the data directory if it is not the default:

   ```bash
   libraryassembler --home /path/to/data serve
   ```

   It starts from the restored data. No setup code is printed, because the library already has an admin. Everyone who was signed in still is, because the session key came with the backup.

If you restore onto the same machine over a library that is damaged, move the damaged data directory aside first (do not delete it until the restore is checked).
