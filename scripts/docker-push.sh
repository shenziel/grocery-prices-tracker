#!/usr/bin/env bash
# Build, tag and push the app images to Docker Hub.
#
#   scripts/docker-push.sh                 # tag = short git commit (+ latest)
#   scripts/docker-push.sh v1.2.0          # explicit tag (+ latest)
#   scripts/docker-push.sh v1.2.0 --no-latest
#   scripts/docker-push.sh --dry-run       # build and tag only, don't push
#
# Images:  $DOCKER_USER/grocery-prices-backend   (FastAPI + Tesseract)
#          $DOCKER_USER/grocery-prices-frontend  (nginx + static pages)
# Env:     DOCKER_USER (default pedroluis95), PLATFORM (e.g. linux/amd64,linux/arm64 -> buildx multi-arch)
#
# The images contain only code: app/, requirements and frontend/. The workbook,
# .env, data/ and backups are excluded by .dockerignore and must be mounted at run time.
set -euo pipefail

DOCKER_USER="${DOCKER_USER:-pedroluis95}"
PREFIX="grocery-prices"
TAG="" LATEST=1 PUSH=1
for arg in "$@"; do
  case "$arg" in
    --no-latest) LATEST=0 ;;
    --dry-run)   PUSH=0 ;;
    -h|--help)   sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*)          echo "Unknown option: $arg" >&2; exit 2 ;;
    *)           TAG="$arg" ;;
  esac
done

cd "$(dirname "$0")/.."

if [[ -z "$TAG" ]]; then
  TAG="$(git rev-parse --short HEAD)"
  if [[ -n "$(git status --porcelain)" ]]; then
    TAG="$TAG-dirty"
    echo "⚠  Uncommitted changes: tagging as $TAG (commit first for a clean tag)."
  fi
fi
if [[ ! "$TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]]; then
  echo "Invalid Docker tag: $TAG" >&2; exit 2
fi

push() {
  docker push "$1" || { echo "✖ Push of $1 failed. Logged in?  docker login -u $DOCKER_USER" >&2; exit 1; }
}

# name -> build context (each context has its own Dockerfile)
declare -A CONTEXTS=([backend]=. [frontend]=frontend)
LABELS=(--label "org.opencontainers.image.revision=$(git rev-parse HEAD)"
        --label "org.opencontainers.image.created=$(date -u +%Y-%m-%dT%H:%M:%SZ)")

for name in backend frontend; do
  repo="$DOCKER_USER/$PREFIX-$name"
  tags=(-t "$repo:$TAG")
  [[ $LATEST -eq 1 ]] && tags+=(-t "$repo:latest")
  echo "▶ $repo:$TAG$([[ $LATEST -eq 1 ]] && echo ' (+latest)')"

  if [[ -n "${PLATFORM:-}" ]]; then
    # Multi-arch builds can't be loaded locally: buildx pushes directly
    [[ $PUSH -eq 1 ]] || { echo "  PLATFORM with --dry-run: only checking the build"; }
    docker buildx build --platform "$PLATFORM" "${LABELS[@]}" "${tags[@]}" \
      $([[ $PUSH -eq 1 ]] && echo --push) "${CONTEXTS[$name]}" \
      || { echo "✖ Build/push failed. Logged in?  docker login -u $DOCKER_USER" >&2; exit 1; }
  else
    docker build "${LABELS[@]}" "${tags[@]}" "${CONTEXTS[$name]}"
    if [[ $PUSH -eq 1 ]]; then
      push "$repo:$TAG"
      [[ $LATEST -eq 1 ]] && push "$repo:latest"
    fi
  fi
done

if [[ $PUSH -eq 1 ]]; then
  echo "✔ Pushed $DOCKER_USER/$PREFIX-{backend,frontend}:$TAG"
else
  echo "✔ Built and tagged locally (dry run, nothing pushed)"
fi
