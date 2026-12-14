"""Sign in on your own computer and hand the logins to a server running `school-mcp serve`.

`school-mcp send-login <command>` signs in here, then starts the command (normally ssh) and gives
it the logins on standard input. `school-mcp import-login` is what it runs at the other end. The
logins are never written to a file on the way, or printed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys

from . import auth

log = logging.getLogger(__name__)


def sites() -> list[str]:
    return ["brightspace", "gradescope"] + (
        [f"mypurdue_{app}" for app in auth.MYPURDUE_APPS] if auth.is_purdue() else [])


async def sign_in() -> tuple[list[str], list[str]]:
    """Sign in everywhere, opening a window only where typing is needed. Returns (done, not done).

    myPurdue goes first: it leads straight to Purdue's sign-in, which then covers Brightspace."""
    done: list[str] = []
    missed: list[str] = []
    if auth.is_purdue():
        from .mypurdue import login_all
        try:
            apps = await login_all()
        except Exception as e:  # noqa: BLE001 - closed window, timeout, site down
            log.info("myPurdue login: %s", type(e).__name__)
            apps = []
        (done if len(apps) == len(auth.MYPURDUE_APPS) else missed).append("myPurdue")
    for name, login in (("Brightspace", auth.browser_login), ("Gradescope", auth.gradescope_login)):
        try:
            s = await login(headless=True) or await login(headless=False)
        except Exception as e:  # noqa: BLE001
            log.info("%s login: %s", name, type(e).__name__)
            s = None
        if s and s.cookies:
            s.save()
        (done if s and s.cookies else missed).append(name)
    return done, missed


async def export() -> dict:
    """The saved sessions, and the browser's cookies so the server can renew them by itself."""
    found = {site: auth.Session.load(site) for site in sites()}
    return {"host": auth.host(), "browser": await auth.profile_cookies(),
            "sessions": {k: {"cookies": s.cookies, "csrf": s.csrf} for k, s in found.items() if s}}


async def load(data: dict) -> None:
    if data.get("host") != auth.host():
        raise ValueError("These logins are for a different Brightspace address.")
    await auth.profile_cookies(add=data["browser"])
    for site in sites():
        s = data["sessions"].get(site)
        if s:
            auth.Session(cookies=s["cookies"], csrf=s["csrf"], site=site).save()


def send_main(command: list[str]) -> int:
    if not command:
        print("Usage: school-mcp send-login <command that runs `school-mcp import-login` on the server>")
        return 2
    print("Signing in. If a window opens, finish the sign-in there.", flush=True)
    done, missed = asyncio.run(sign_in())
    if missed:
        print(f"Not finished here: {', '.join(missed)}.")
    if not done:
        return 1
    print(f"Signed in here: {', '.join(done)}. Sending to the server...", flush=True)
    return subprocess.run(command, input=json.dumps(asyncio.run(export())).encode()).returncode


def import_main() -> int:
    from .remote import check
    try:
        asyncio.run(load(json.loads(sys.stdin.buffer.read())))
    except Exception as e:  # noqa: BLE001
        # Only our own message: others could quote what was sent.
        print(e if type(e) is ValueError else f"Couldn't read the logins ({type(e).__name__}).")
        return 1
    result = asyncio.run(check())
    for site, ok in result.items():
        print(f"  {site}: {'signed in' if ok else 'NOT signed in'}")
    return 0 if all(result.values()) else 1
