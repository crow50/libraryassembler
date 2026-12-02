# Agent Workflow

- **Shared Workspace**: All agents work in the project root.
- **Directories**:
  - `docs/`: Documentation and written content.
  - `designs/`: Design specs and visual plans.
  - `assets/`: Final creative assets.
  - `src/`: Source code.
- **Mandatory Git**:
  - Commit deliverables (code, designs, docs, assets) directly to the repository.
  - No "mental notes" or local-only files.
  - Commit early and often.
- **Branching**: Use feature branches for new work (`feature/name`).
- **Pull Requests**: Open PRs for review before merging to main.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues for `crow50/libraryassembler` (via the `gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `CONTEXT.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.
