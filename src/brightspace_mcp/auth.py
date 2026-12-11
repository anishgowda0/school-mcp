"""Brightspace session handling.

No API key: the user logs in through a real browser (school SSO + Duo) and we
reuse that session's cookies plus the page's CSRF token. The password never
passes through this code. Everything is kept under ~/.brightspace-mcp, outside
the repository.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_HOST = "https://purdue.brightspace.com"
LOGIN_TIMEOUT_MS = 5 * 60 * 1000


def host() -> str:
    return os.environ.get("BRIGHTSPACE_HOST", DEFAULT_HOST).rstrip("/")


def state_dir() -> Path:
    d = Path(os.environ.get("BRIGHTSPACE_MCP_HOME", Path.home() / ".brightspace-mcp"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def session_file() -> Path:
    return state_dir() / "session.json"


def profile_dir() -> Path:
    return state_dir() / "profile"


@dataclass
class Session:
    cookies: dict[str, str] = field(default_factory=dict)
    csrf: str | None = None

    def save(self) -> None:
        p = session_file()
        p.write_text(json.dumps({"cookies": self.cookies, "csrf": self.csrf}))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    @classmethod
    def load(cls) -> "Session | None":
        p = session_file()
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            return None
        return cls(cookies=data.get("cookies") or {}, csrf=data.get("csrf"))


def _logged_in(url: str) -> bool:
    return "/d2l/" in url and "/d2l/login" not in url


async def browser_login(headless: bool) -> Session | None:
    """Open the saved browser profile and pull the session out of it.

    headless=True only succeeds when the profile's SSO login is still valid.
    headless=False shows a window and waits for the user to finish logging in.
    """
    from playwright.async_api import async_playwright

    base = host()
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(profile_dir()), headless=headless
        )
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(f"{base}/d2l/home", wait_until="domcontentloaded")
            if not _logged_in(page.url) or not page.url.startswith(base):
                if headless:
                    return None
                await page.wait_for_url(
                    lambda u: u.startswith(base) and _logged_in(u),
                    timeout=LOGIN_TIMEOUT_MS,
                )
            await page.wait_for_load_state("domcontentloaded")
            csrf = await page.evaluate(
                "() => { try { return localStorage.getItem('XSRF.Token'); }"
                " catch (e) { return null; } }"
            )
            cookies = {
                c["name"]: c["value"]
                for c in await ctx.cookies(base)
            }
            return Session(cookies=cookies, csrf=csrf)
        finally:
            await ctx.close()
