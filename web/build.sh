#!/bin/bash
# Build the dashboard (React + Vite) outside this folder, so node_modules never lands in it.
#   ./build.sh install   install exact versions from package-lock.json (first time / after changes)
#   ./build.sh preview   the production build on http://localhost:5174 with the same fixture data
#   ./build.sh dev       dev server on http://localhost:5173 with fixture data (FIXTURE=dir)
#   ./build.sh build     static build into ./dist, which is committed (the Studio has no Node)
#   ./build.sh hash      fingerprint of the page source, saved as dist/.source
# To go live: build, commit, push, then run ~/darkbloom-dash/update.sh on the Studio.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
source_hash() {
  (cd "$SRC" && find src index.html package.json package-lock.json vite.config.js -type f ! -name .DS_Store ! -name '*.bak*' | LC_ALL=C sort |
    while IFS= read -r f; do shasum -a 256 "$f"; done | shasum -a 256 | cut -c1-64)
}
if [ "${1:-}" = hash ]; then source_hash; exit; fi
WORK="$HOME/Library/Caches/darkbloom-dash-web"
mkdir -p "$WORK"
rsync -a --delete --exclude node_modules --exclude dist --exclude build.sh "$SRC/" "$WORK/"
cd "$WORK"
case "${1:-build}" in
  install) npm install --no-audit --no-fund; cp package-lock.json "$SRC/" ;;
  dev) npx vite --port 5173 ;;
  preview) npx vite build >/dev/null && npx vite preview --port 5174 --strictPort ;;
  build)
    # One command per line so set -e stops at a failed build
    npx vite build
    rm -rf "$SRC/dist"; cp -R dist "$SRC/dist"
    source_hash > "$SRC/dist/.source" ;;
  *) echo "usage: $0 install|dev|preview|build|hash"; exit 1 ;;
esac
