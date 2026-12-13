"""`school-mcp setup`: configure the server and register it with Claude Code, Codex and
Claude Desktop. Safe to re-run (it replaces its own entries and leaves everything else)."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from importlib import resources
from pathlib import Path

from . import auth

NAME = "school"


def say(msg: str = "") -> None:
    print(msg, flush=True)


def ask(question: str, default: str, assume_yes: bool) -> str:
    if assume_yes or not sys.stdin or not sys.stdin.isatty():
        return default
    try:
        ans = input(f"{question} [{default}]: ").strip()
    except EOFError:
        return default
    return ans or default


def yes(question: str, assume_yes: bool, default: bool = True) -> bool:
    ans = ask(question, "Y" if default else "n", assume_yes).lower()
    return ans.startswith("y")


def normalize_host(h: str) -> str:
    h = h.strip().rstrip("/")
    if not re.match(r"^https?://", h):
        h = "https://" + h
    m = re.match(r"^(https?://[^/]+)", h)  # drop paths like /d2l/home/123
    return m.group(1) if m else h


def server_command() -> str:
    """The console script that starts the server (in the same environment as this code)."""
    scripts = Path(sys.executable).parent
    for name in ("school-mcp.exe", "school-mcp", "brightspace-mcp.exe", "brightspace-mcp"):
        if (scripts / name).exists():
            return str(scripts / name)
    return str(scripts / ("school-mcp.exe" if os.name == "nt" else "school-mcp"))


# ------------------------------------------------------------ Claude Desktop
def desktop_config_paths(home: Path | None = None, env: dict | None = None) -> list[Path]:
    """Every claude_desktop_config.json this user's Claude Desktop may read.

    Installs differ: the classic one uses %APPDATA%\\Claude, the Store/MSIX build keeps a
    virtualised copy under Packages\\Claude_*, and newer builds use %LOCALAPPDATA%\\Claude-Data.
    Existing files are all updated; if none exists, one is created where the app lives.
    """
    env = env if env is not None else os.environ
    home = home or Path.home()
    out: list[Path] = []
    if os.name == "nt" or env.get("APPDATA"):
        appdata = Path(env.get("APPDATA", home / "AppData/Roaming"))
        local = Path(env.get("LOCALAPPDATA", home / "AppData/Local"))
        found = (sorted(local.glob("Claude-Data/*/claude_desktop_config.json"))
                 + [p for p in [appdata / "Claude/claude_desktop_config.json"] if p.exists()]
                 + sorted(local.glob("Packages/Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json")))
        if found:
            return found
        data = sorted(p for p in local.glob("Claude-Data/*") if p.is_dir())
        if data:
            return [data[0] / "claude_desktop_config.json"]
        if (appdata / "Claude").is_dir():
            return [appdata / "Claude/claude_desktop_config.json"]
        return out
    mac = home / "Library/Application Support/Claude"
    linux = home / ".config/Claude"
    for d in (mac, linux):
        if d.is_dir():
            out.append(d / "claude_desktop_config.json")
    return out


def register_desktop(path: Path, command: str) -> None:
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        backup = path.with_name(path.name + ".bak-school-mcp")
        if not backup.exists():
            shutil.copy2(path, backup)
    servers = data.setdefault("mcpServers", {})
    servers.pop("brightspace", None)  # older name of this server
    servers[NAME] = {"command": command, "args": []}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ------------------------------------------------------------ CLIs
def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def register_claude_code(command: str) -> str:
    exe = shutil.which("claude")
    if not exe:
        return "skipped (Claude Code CLI not found)"
    for old in (NAME, "brightspace"):
        _run([exe, "mcp", "remove", old, "--scope", "user"])
    code, out = _run([exe, "mcp", "add", "--scope", "user", NAME, "--", command])
    return "registered" if code == 0 else f"failed: {out[-300:]}"


def register_codex(command: str) -> str:
    exe = shutil.which("codex")
    if not exe:
        return "skipped (Codex CLI not found)"
    for old in (NAME, "brightspace"):
        _run([exe, "mcp", "remove", old])
    code, out = _run([exe, "mcp", "add", NAME, "--", command])
    return "registered" if code == 0 else f"failed: {out[-300:]}"


# ------------------------------------------------------------ /school skill
PURDUE_TRIGGERS = (
    " Also covers a Purdue degree through myPurdue: degree audit, planning future semesters, changing "
    "major or adding a minor, transcript, holds, class schedule, finals, class search and prerequisites, "
    "textbooks, transfer credit, and how hard a course or professor is (past grades, ratings).")


def skill_text(purdue: bool = False) -> str:
    """The /school instructions; purdue adds the myPurdue tools, which other schools don't have."""
    files = resources.files("brightspace_mcp")
    s = files.joinpath("skill/SKILL.md").read_text(encoding="utf-8")
    if purdue:
        s = re.sub(r"^(description:.*)$", lambda m: m[1] + PURDUE_TRIGGERS, s, count=1, flags=re.M)
        s = s.rstrip("\n") + "\n" + files.joinpath("skill/PURDUE.md").read_text(encoding="utf-8")
    return s


def chat_skill_text(purdue: bool = False) -> str:
    """Version for Claude chat uploads: no $ARGUMENTS / argument-hint."""
    s = skill_text(purdue)
    s = re.sub(r"^argument-hint:.*\n", "", s, flags=re.M)
    s = s.replace("Use the `school` MCP tools for this request: $ARGUMENTS",
                  "Use the `school` MCP tools to do what the user asked.")
    s = s.replace("If the request above is empty, give me", "If they just typed /school with nothing else, give")
    return s


def install_skills(home: Path | None = None) -> list[str]:
    home = home or Path.home()
    purdue = auth.is_purdue()
    done = []
    if (home / ".claude").is_dir() or shutil.which("claude"):
        d = home / ".claude/skills" / NAME
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(skill_text(purdue), encoding="utf-8")
        old = home / ".claude/skills/brightspace"
        if (old / "SKILL.md").exists() and "brightspace MCP server" in (old / "SKILL.md").read_text(encoding="utf-8"):
            shutil.rmtree(old)
        done.append(f"Claude Code: /school ({d})")
    if (home / ".codex").is_dir() or shutil.which("codex"):
        d = home / ".codex/prompts"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{NAME}.md").write_text(skill_text(purdue), encoding="utf-8")
        done.append(f"Codex: /prompts:school ({d / (NAME + '.md')})")
    z = auth.state_dir() / "school-skill.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("school/SKILL.md", chat_skill_text(purdue))
    done.append(f"Claude chat: upload {z} under Settings > Capabilities > Skills (optional)")
    return done


# ------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="school-mcp setup", description=__doc__)
    ap.add_argument("--host", help="Brightspace address, e.g. https://purdue.brightspace.com")
    ap.add_argument("--yes", "-y", action="store_true", help="accept defaults, don't ask")
    ap.add_argument("--no-login", action="store_true", help="skip opening the login windows")
    ap.add_argument("--no-register", action="store_true", help="don't touch Claude/Codex settings")
    args = ap.parse_args(argv)

    say("== School MCP setup ==")
    cfg = auth.config()
    host = normalize_host(args.host or ask(
        "Your school's Brightspace address", cfg.get("brightspace_host") or auth.DEFAULT_HOST, args.yes))
    cfg["brightspace_host"] = host
    (auth.state_dir() / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    say(f"Brightspace: {host}")

    command = server_command()
    if not args.no_register:
        say("\nConnecting it to your apps:")
        say(f"  Claude Code:    {register_claude_code(command)}")
        say(f"  Codex:          {register_codex(command)}")
        paths = desktop_config_paths()
        if not paths:
            say("  Claude Desktop: skipped (not installed)")
        for p in paths:
            try:
                register_desktop(p, command)
                say(f"  Claude Desktop: registered ({p})")
            except (OSError, ValueError) as e:
                say(f"  Claude Desktop: failed to update {p}: {e}")
        say("\n/school command:")
        for line in install_skills():
            say(f"  {line}")

    if not args.no_login:
        from .client import Brightspace
        from .gradescope import Gradescope
        say("")
        if yes("Log in to Brightspace now? A browser window will open", args.yes):
            s = asyncio.run(auth.browser_login(headless=False))
            if s and s.cookies:
                s.save()
                try:
                    who = asyncio.run(Brightspace(session=s).whoami())
                    say(f"  Brightspace: logged in as {who.get('FirstName')} {who.get('LastName')}")
                except Exception as e:  # login saved; whoami is just a check
                    say(f"  Brightspace: login saved, but the check failed: {e}")
            else:
                say("  Brightspace: login didn't finish; run `school-mcp login` later.")
        if yes("Do you use Gradescope? Log in now", args.yes):
            s = asyncio.run(auth.gradescope_login(headless=False))
            if s and s.cookies:
                s.save()
                n = len(asyncio.run(Gradescope(session=s).courses()))
                say(f"  Gradescope: logged in ({n} courses)")
            else:
                say("  Gradescope: login didn't finish; run `school-mcp login gradescope` later.")
        if auth.is_purdue() and yes("Connect myPurdue too (degree audit, transcript, class search)", args.yes):
            from .mypurdue import login_all
            try:
                done = asyncio.run(login_all())
                say(f"  myPurdue: logged in ({len(done)} of {len(auth.MYPURDUE_APPS)} parts)")
            except Exception as e:  # each tool signs in again by itself when needed
                say(f"  myPurdue: login didn't finish ({str(e).splitlines()[0][:120]}); "
                    "run `school-mcp login mypurdue` later.")

    say("\nDone. Fully quit and reopen Claude Desktop (tray icon > Quit), and start new")
    say("Claude Code / Codex sessions, to load the `school` tools. Then try: \"what's due this week?\"")
    return 0
