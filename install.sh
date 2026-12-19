#!/usr/bin/env bash
# Install or update the software factory in a project.
#
#   ./install.sh <project-dir>            install, or update the kit files in place
#   ./install.sh <project-dir> --dry-run  show what would change
#
# Kit files (skill, agents, bin, dashboard, reviewing.md, sources) are overwritten on every run.
# Project files (config.json, context.md, policy.md, learnings.md, backlog.md, out-of-scope.md)
# are created once and never touched again: they belong to the project.
set -euo pipefail

KIT_HOME="$(cd "$(dirname "$0")" && pwd)"
TARGET="${1:-}"
DRY="${2:-}"
[ -n "$TARGET" ] || { echo "usage: $0 <project-dir> [--dry-run]" >&2; exit 1; }
TARGET="$(cd "$TARGET" && pwd)"
git -C "$TARGET" rev-parse --git-dir >/dev/null 2>&1 || { echo "$TARGET is not a git repo" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }

say() { printf '%s\n' "$*"; }
copy() { # src dst
  if [ "$DRY" = "--dry-run" ]; then
    if [ ! -e "$2" ]; then say "  + $2"; elif ! cmp -s "$1" "$2"; then say "  ~ $2"; fi
    return
  fi
  mkdir -p "$(dirname "$2")"
  cp "$1" "$2"
}

say "Kit files -> $TARGET"
( cd "$KIT_HOME/kit" && find . -type f ! -name '.DS_Store' ! -name '*.pyc' ! -path '*/__pycache__/*' ) | while read -r f; do
  copy "$KIT_HOME/kit/$f" "$TARGET/${f#./}"
done

# Report factory agents this kit version no longer ships. Never delete: the project may have added its own.
for f in "$TARGET"/.claude/agents/factory-*.md; do
  [ -e "$f" ] || continue
  [ -e "$KIT_HOME/kit/.claude/agents/$(basename "$f")" ] || say "  ? .claude/agents/$(basename "$f") is not in the kit (yours, or obsolete)"
done

say "Project files (created only if missing)"
NAME="$(basename "$TARGET")"
for f in "$KIT_HOME"/templates/factory/*; do
  dst="$TARGET/factory/$(basename "$f")"
  if [ -e "$dst" ]; then say "  = factory/$(basename "$f") (kept)"; continue; fi
  if [ "$DRY" = "--dry-run" ]; then say "  + $dst"; continue; fi
  sed "s/PROJECT_NAME/$NAME/g" "$f" > "$dst"
  say "  + factory/$(basename "$f")"
done

if [ "$DRY" != "--dry-run" ]; then
  chmod +x "$TARGET/factory/bin/"*.py
  mkdir -p "$TARGET/factory/jobs" "$TARGET/factory/inbox/raw"
  VERSION="$(git -C "$KIT_HOME" rev-parse --short HEAD 2>/dev/null || echo dev)"
  printf '{ "kit": "%s", "installed": "%s", "from": "%s" }\n' "$VERSION" "$(date -u +%FT%TZ)" "$KIT_HOME" > "$TARGET/factory/.kit-version"
  [ -f "$TARGET/factory/board.json" ] || python3 "$TARGET/factory/bin/factory.py" sync >/dev/null
fi

cat <<EOF

Done. Next, in $TARGET:
  1. Restart Claude Code there, so it loads the new agents and the /factory skill.
  2. /factory setup     fit config.json, context.md and policy.md to this repo
  3. /factory serve     open the dashboard
  4. /factory <feature> run a job
EOF
