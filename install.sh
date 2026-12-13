#!/usr/bin/env bash
# School MCP installer for macOS and Linux: Brightspace, Gradescope, myPurdue and BoilerClasses.
#
#   curl -fsSL https://raw.githubusercontent.com/anishgowda0/school-mcp/main/install.sh | bash
#
# Re-run the same command to update. Installs into ~/.local/share/school-mcp and
# registers the "school" MCP server with Claude Code, Codex and Claude Desktop.
# Optional environment variables:
#   SCHOOL_MCP_DIR     install folder (default ~/.local/share/school-mcp)
#   SCHOOL_MCP_SOURCE  local folder to install from instead of downloading (for testing)
#   SCHOOL_MCP_ARGS    extra arguments for `school-mcp setup`, e.g. "--yes --no-login"
#                      (not at Purdue? "--host https://yourschool.brightspace.com")
set -euo pipefail

REPO="anishgowda0/school-mcp"
BRANCH="main"
DIR="${SCHOOL_MCP_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/school-mcp}"

step() { printf '\033[36m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

printf '\033[32mSchool MCP installer (Brightspace, Gradescope, myPurdue, BoilerClasses)\033[0m\n'

# 1. Python 3.10+
step "Looking for Python 3.10+"
find_python() {
  local c
  for c in python3.13 python3.12 python3.14 python3.11 python3.10 python3 python; do
    if command -v "$c" >/dev/null 2>&1 &&
       "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      command -v "$c"; return 0
    fi
  done
  return 1
}
PY="$(find_python || true)"
if [ -z "$PY" ]; then
  if [ "$(uname -s)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
    step "Installing Python 3.12 with Homebrew"
    brew install python@3.12
    PY="$(find_python || true)"
  fi
  [ -n "$PY" ] || die "Python 3.10+ is needed. Install it (macOS: https://www.python.org/downloads/ or 'brew install python'; Linux: your package manager) and run this again."
fi
echo "    using: $("$PY" --version)"

# 2. Get the code
mkdir -p "$DIR"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [ -n "${SCHOOL_MCP_SOURCE:-}" ]; then
  step "Copying from $SCHOOL_MCP_SOURCE"
  FROM="$SCHOOL_MCP_SOURCE"
else
  step "Downloading $REPO ($BRANCH)"
  curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar -xz -C "$TMP"
  FROM="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
fi
rm -rf "$DIR/src"
mkdir -p "$DIR/src"
( cd "$FROM" && tar --exclude=.git --exclude=.venv --exclude=.pytest_cache -cf - . ) | ( cd "$DIR/src" && tar -xf - )

# 3. Private Python environment
VENV="$DIR/venv"
if [ ! -x "$VENV/bin/python" ]; then
  step "Creating a private Python environment"
  "$PY" -m venv "$VENV" || die "Couldn't create a virtual environment. On Debian/Ubuntu: sudo apt install python3-venv"
fi

step "Installing the server (a minute or two)"
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip >/dev/null
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$DIR/src"

step "Installing the browser it logs in with (Chromium, ~150 MB, first time only)"
"$VENV/bin/python" -m playwright install chromium || die "Playwright couldn't install Chromium (see above)."

# Linux often lacks Chromium's system libraries; installing them needs sudo, so ask.
if ! "$VENV/bin/python" - <<'EOF' >/dev/null 2>&1
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        await (await p.chromium.launch(headless=True)).close()
asyncio.run(main())
EOF
then
  printf '\033[33mChromium needs some system libraries. Install them with:\n  sudo "%s" -m playwright install-deps chromium\nthen run this installer again.\033[0m\n' "$VENV/bin/python"
  exit 1
fi

# 4. Configure + register + log in. Read answers from the terminal even when this
# script itself arrives on stdin (curl ... | bash).
step "Setting up"
# shellcheck disable=SC2086
if [ -r /dev/tty ] && { : </dev/tty; } 2>/dev/null; then
  "$VENV/bin/school-mcp" setup ${SCHOOL_MCP_ARGS:-} </dev/tty
else
  "$VENV/bin/school-mcp" setup --yes ${SCHOOL_MCP_ARGS:-}
fi

echo
printf '\033[32mInstalled in %s\033[0m\n' "$DIR"
echo "Log in again any time with:  \"$VENV/bin/school-mcp\" login   /   \"$VENV/bin/school-mcp\" login gradescope   /   \"$VENV/bin/school-mcp\" login mypurdue"
