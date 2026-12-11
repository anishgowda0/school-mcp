"""Session handling for Brightspace and Gradescope.

No API keys: the user logs in through a real browser (school SSO + Duo) and we
reuse that session's cookies (plus Brightspace's CSRF token). Passwords never
pass through this code. One browser profile is shared, so a Purdue SSO login
made for one site usually lets the other log in silently. Everything is kept
under ~/.brightspace-mcp, outside the repository.
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_HOST = "https://purdue.brightspace.com"
GRADESCOPE = "https://www.gradescope.com"
LOGIN_TIMEOUT_MS = 5 * 60 * 1000

# Only one browser may hold the profile at a time.
_browser_lock: asyncio.Lock | None = None


def _lock() -> asyncio.Lock:
    global _browser_lock
    if _browser_lock is None:
        _browser_lock = asyncio.Lock()
    return _browser_lock


def config() -> dict:
    """Settings saved by `school-mcp setup` (~/.brightspace-mcp/config.json)."""
    try:
        return json.loads((state_dir() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def host() -> str:
    """Brightspace address: $BRIGHTSPACE_HOST, else the one saved by setup, else Purdue's."""
    h = os.environ.get("BRIGHTSPACE_HOST") or config().get("brightspace_host") or DEFAULT_HOST
    return h.rstrip("/")


def state_dir() -> Path:
    d = Path(os.environ.get("BRIGHTSPACE_MCP_HOME", Path.home() / ".brightspace-mcp"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def session_file(site: str = "brightspace") -> Path:
    return state_dir() / ("session.json" if site == "brightspace" else f"{site}_session.json")


def profile_dir() -> Path:
    return state_dir() / "profile"


@dataclass
class Session:
    cookies: dict[str, str] = field(default_factory=dict)
    csrf: str | None = None
    site: str = "brightspace"

    def save(self) -> None:
        p = session_file(self.site)
        p.write_text(json.dumps({"cookies": self.cookies, "csrf": self.csrf}))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    @classmethod
    def load(cls, site: str = "brightspace") -> "Session | None":
        p = session_file(site)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            return None
        return cls(cookies=data.get("cookies") or {}, csrf=data.get("csrf"), site=site)


def _bs_logged_in(url: str) -> bool:
    return url.startswith(host()) and "/d2l/" in url and "/d2l/login" not in url


def _gs_logged_in(url: str) -> bool:
    return url.startswith(GRADESCOPE + "/") and ("/account" in url or "/courses" in url)


def _missing_browser(e: Exception) -> bool:
    msg = str(e)
    return ("Executable doesn't exist" in msg or "is not found at" in msg
            or ("playwright install" in msg.lower()))


async def _open_profile(p, headless: bool):
    """Launch the login browser: Playwright's Chromium if installed, else the user's own
    Chrome or Edge, else download Chromium once (e.g. when installed as a Claude Desktop
    extension, which installs the Python packages but not the browser)."""
    try:
        return await p.chromium.launch_persistent_context(str(profile_dir()), headless=headless)
    except Exception as e:  # noqa: BLE001 - Playwright raises a generic Error
        if not _missing_browser(e):
            raise
    for channel in ("chrome", "msedge"):
        try:
            return await p.chromium.launch_persistent_context(
                str(state_dir() / f"profile-{channel}"), headless=headless, channel=channel)
        except Exception:  # noqa: BLE001 - channel not installed
            continue
    import subprocess
    import sys
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return await p.chromium.launch_persistent_context(str(profile_dir()), headless=headless)


async def _login(start: str, cookie_base: str, ok, headless: bool, csrf_js: str | None, site: str):
    from playwright.async_api import async_playwright

    async with _lock(), async_playwright() as p:
        ctx = await _open_profile(p, headless)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(start, wait_until="domcontentloaded")
            if not ok(page.url):
                if headless:
                    return None
                await page.wait_for_url(ok, timeout=LOGIN_TIMEOUT_MS)
            await page.wait_for_load_state("domcontentloaded")
            csrf = await page.evaluate(csrf_js) if csrf_js else None
            cookies = {c["name"]: c["value"] for c in await ctx.cookies(cookie_base)}
            return Session(cookies=cookies, csrf=csrf, site=site)
        finally:
            await ctx.close()


async def browser_login(headless: bool) -> Session | None:
    """Brightspace session from the saved browser profile.

    headless=True only succeeds when the profile's SSO login is still valid.
    headless=False shows a window and waits for the user to finish logging in.
    """
    return await _login(
        f"{host()}/d2l/home", host(), _bs_logged_in, headless,
        "() => { try { return localStorage.getItem('XSRF.Token'); } catch (e) { return null; } }",
        "brightspace",
    )


async def gradescope_login(headless: bool) -> Session | None:
    """Gradescope session from the saved browser profile (see browser_login)."""
    return await _login(
        f"{GRADESCOPE}/account", GRADESCOPE, _gs_logged_in, headless, None, "gradescope"
    )
