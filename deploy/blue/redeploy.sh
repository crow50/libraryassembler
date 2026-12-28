#!/usr/bin/env bash
# Bring blue up to date with what CI published: back up, pull the image, restart the compose service, check it.
#
#   ./redeploy.sh              the image tagged latest (what the last publish from main made)
#   ./redeploy.sh <commit id>  that commit's image, once CI has published it (waits up to 25 minutes)
#
# A merge to main is not deployable until the "Publish image" workflow has finished for it (gh run watch). A commit that
# changes only docs publishes nothing, so use latest for it. The live copy is ~/libraryassembler-blue/redeploy.sh; this
# is its mirror in the repository (deploy/blue).
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=ghcr.io/crow50/libraryassembler
TAG="${1:-latest}"
if [ "$TAG" != latest ] && [ "${#TAG}" -ne 40 ]; then
  echo "give the full 40-character commit id, or nothing for latest" >&2
  exit 2
fi

cd compose/library
printf 'LA_TAG=%s\n' "$TAG" > .env

# Back up first, from the running container, into ~/libraryassembler-backups.
if docker compose ps --status running --quiet library | grep -q .; then
  docker compose exec -T library libraryassembler backup /backups
fi

# Wait for the image of a given commit to be published.
if [ "$TAG" != latest ]; then
  for _ in $(seq 1 100); do
    docker manifest inspect "$IMAGE:$TAG" >/dev/null 2>&1 && break
    echo "waiting for $IMAGE:$TAG to be published..."
    sleep 15
  done
  docker manifest inspect "$IMAGE:$TAG" >/dev/null
fi

docker compose pull library
docker compose up -d library

# The container brings the schema up to date as it starts, then serves.
for _ in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8801/api/v1/health >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS https://blue.tailefbcd2.ts.net:8800/api/v1/health && echo
docker compose ps library
if [ "$TAG" != latest ]; then
  curl -fsS http://127.0.0.1:8801/api/v1/health | grep -q "(${TAG:0:7})" || { echo "running a different commit than $TAG" >&2; exit 1; }
fi
echo "running image: $(docker inspect --format '{{.Image}}' libraryassembler | cut -c1-19) ($TAG)"
