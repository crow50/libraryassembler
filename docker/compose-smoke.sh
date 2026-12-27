#!/usr/bin/env bash
# Prove compose.yaml does what docs/docker.md says, with an empty data folder and no registry (#98):
#   * the container starts, answers /api/v1/health and serves the setup page;
#   * the setup code is in `docker compose logs`;
#   * the process runs as the chosen user, and what the library writes into a root belongs to that user;
#   * a root and the completed-downloads folder sit on one mount, so a hardlink between them works.
# Usage: LA_IMAGE=<an image already built> docker/compose-smoke.sh   (run from the repository root, as a user that
# may use Docker). It leaves nothing behind.
set -euo pipefail

: "${LA_IMAGE:?set LA_IMAGE to the image to test}"
work="$(mktemp -d)"
project="la-smoke-$$"
export LA_IMAGE LA_UID="$(id -u)" LA_GID="$(id -g)" LA_DATA="$work/data" LA_MEDIA="$work/media" LA_PORT="127.0.0.1:18000"
mkdir -p -m 0700 "$LA_DATA"
mkdir -p "$LA_MEDIA/books" "$LA_MEDIA/audiobooks" "$LA_MEDIA/downloads"
compose=(docker compose --project-name "$project" --file compose.yaml)

cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then "${compose[@]}" logs --no-color || true; fi
    "${compose[@]}" down --volumes --timeout 5 >/dev/null 2>&1 || true
    rm -rf "$work"
    exit "$status"
}
trap cleanup EXIT

"${compose[@]}" config --quiet
"${compose[@]}" up --detach --no-build

for _ in $(seq 1 40); do
    curl --fail --silent http://127.0.0.1:18000/api/v1/health >/dev/null && break
    sleep 1
done
curl --fail --silent http://127.0.0.1:18000/api/v1/health | grep -q '"status":"ok"'

# The setup page is served, and the code to use on it is in the log.
curl --fail --silent http://127.0.0.1:18000/setup | grep -qi "setup code"
"${compose[@]}" logs --no-color library | grep -Eq 'Setup code: [A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}'

# The user the household chose, not root, not the image's own.
test "$("${compose[@]}" exec -T library id -u)" = "$LA_UID"
test "$("${compose[@]}" exec -T library id -g)" = "$LA_GID"

# What the library writes into a root is that user's: checking a root and making its working folder, as saving it does.
"${compose[@]}" exec -T library python -I -c "
from libraryassembler.library import roots
roots.check_root('/media/books')
roots.prepare_working_folder('/media/books')
"
test "$(stat -c %u "$LA_MEDIA/books/.libraryassembler")" = "$LA_UID"
test "$(stat -c %u "$LA_DATA/config.toml")" = "$LA_UID"

# A root and the completed-downloads folder on one mount: a hardlink between them works (so a torrent is not copied).
"${compose[@]}" exec -T library python -I -c "
import os
open('/media/downloads/finished.epub', 'w').close()
os.link('/media/downloads/finished.epub', '/media/books/finished.epub')
"
test "$(stat -c %h "$LA_MEDIA/downloads/finished.epub")" = "2"

echo "compose.yaml: ok"
