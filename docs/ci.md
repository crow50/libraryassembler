# CI

What runs when. Everything is in `.github/workflows`, and every job runs on a GitHub-hosted runner.

## When things run

Checks run on pull requests, not on pushes: a branch with an open pull request used to run everything twice, and
nothing here deploys from Actions: blue is redeployed by hand with `redeploy.sh`, which pulls the image the Publish image workflow made (docs/docker.md). A new commit cancels the older run on
the same pull request.

| Workflow | When |
|---|---|
| CI (`ci.yml`), jobs `test (sqlite)` and `test (postgresql)` | a pull request that changes code, tests or tool settings |
| Gitleaks Scan (`gitleaks-scanning.yml`) | every pull request to `main` (quick: its commits only); every Sunday (the whole history); or by hand |
| Semgrep (`semgrep.yml`) | every pull request; or by hand. Not on a push and not on a schedule |
| Docker (`docker.yml`): Dockerfile lint, then build, start, health check and SBOM | a pull request that changes the Dockerfile, its lock file, `pyproject.toml`, `src/` or the workflow; a published release; or by hand. Not on a push to `main` |
| Publish image (`publish-image.yml`): build for amd64 and arm64, push to ghcr.io | a push to `main` that changes the Dockerfile, entrypoint, lock file, `pyproject.toml`, `src/` or the workflow; or by hand. It publishes what a pull request already built and checked |

CI runs when a pull request touches `src/`, `tests/`, `docs/reasons.md` (a test keeps it in step with the code),
`pyproject.toml`, `.flake8` or the workflow itself. A change that touches only other documentation or the designs
skips it, but the Gitleaks scan still runs: a secret can sit in a Markdown file.

The full-history Gitleaks scan is weekly because history does not change, but the rules do. The heavy scans (Semgrep and
the image build) are pull-request only: nothing reaches `main` except through a pull request, so a run on the merge is
a repeat. Run Semgrep from the Actions tab when you want newer rules applied to old code.
