#!/bin/bash
# check.sh: stops private details from being committed (staged) or pushed (push). (2026-12-23)
# Findings are named by file and line, never shown. Turn on: git config core.hooksPath .githooks
set -uo pipefail
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
cd "$(git rev-parse --show-toplevel)" || exit 1
WORDS="$(git rev-parse --git-common-dir)/private-words"
ZERO='^0+$'
stop() { printf '\nStopped: %s\nNothing was %s.\n' "$1" "$2" >&2; exit 1; }
command -v gitleaks >/dev/null || stop "gitleaks isn't installed, so this can't be checked (brew install gitleaks)" "sent"

leaks() { gitleaks "$@" -c .gitleaks.toml --redact --no-banner --log-level error --verbose >&2; }
# one word per line; empty lines would match everything
words() { [ -f "$WORDS" ] && grep -v '^[[:space:]]*$' "$WORDS"; }
has_word() { local w; w=$(words) || return 1; grep -qiF -e "$w"; }
names_check() {   # <done word>, then git arguments that make a diff
  local done="$1" f; shift
  git "$@" --name-only -z --diff-filter=d --format= | while IFS= read -r -d '' f; do
    [ -n "$f" ] || continue
    if git check-ignore -q --no-index -- "$f"; then echo "  $f is on the ignore list" >&2; exit 1; fi
    if printf '%s' "$f" | has_word; then echo "  a file name contains a private word" >&2; exit 1; fi
    if git "$@" -p --text --no-color --no-ext-diff --format= -- ":(literal)$f" | grep '^+' | has_word; then echo "  $f contains a private word" >&2; exit 1; fi
  done || stop "private details in the files above" "$done"
}

case "${1:-}" in
  staged)
    leaks git --pre-commit --staged . || stop "the lines above look private" "committed"
    names_check committed diff --cached ;;
  push)
    while read -r _ new _ old; do
      [[ "$new" =~ $ZERO ]] && continue                  # deleting a branch
      if [[ "$old" =~ $ZERO ]] || ! git cat-file -e "$old" 2>/dev/null; then range=("$new" --not --remotes); else range=("$old..$new"); fi
      [ -n "$(git rev-list "${range[@]}")" ] || continue
      leaks git --log-opts="${range[*]}" . || stop "the lines above look private" "pushed"
      about=$(git log --format='%an <%ae>%n%cn <%ce>%n%B' "${range[@]}")
      printf '%s\n' "$about" | leaks stdin || stop "a commit message or its author looks private" "pushed"
      if printf '%s\n' "$about" | has_word; then stop "a commit message or its author contains a private word" "pushed"; fi
      for c in $(git rev-list "${range[@]}"); do names_check pushed show -m "$c"; done
    done ;;
  *) echo "usage: check.sh staged|push" >&2; exit 2 ;;
esac
