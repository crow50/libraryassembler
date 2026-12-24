# CI

What runs when. Everything is in `.github/workflows`, and every job runs on a GitHub-hosted runner.

## When things run

Checks run on pull requests, not on pushes: a branch with an open pull request used to run everything twice, and
nothing here deploys from Actions (blue is redeployed by hand with `redeploy.sh`). A new commit cancels the older run on
the same pull request.

| Workflow | When |
|---|---|
| CI (`ci.yml`), jobs `test (sqlite)` and `test (postgresql)` | a pull request that changes code, tests or tool settings |
| Gitleaks Scan (`gitleaks-scanning.yml`) | every pull request to `main` (quick: its commits only); every Sunday (the whole history); or by hand |

CI runs when a pull request touches `src/`, `tests/`, `docs/reasons.md` (a test keeps it in step with the code),
`pyproject.toml`, `.flake8` or the workflow itself. A change that touches only other documentation or the designs
skips it, but the Gitleaks scan still runs: a secret can sit in a Markdown file.

The full-history Gitleaks scan is weekly because history does not change, but the rules do.
