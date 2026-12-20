"""Session handling for Brightspace, Gradescope and Purdue's myPurdue apps.

No API keys: the user logs in through a real browser (school SSO + Duo) and we
reuse that session's cookies (plus Brightspace's CSRF token). Passwords never
pass through this code. One browser profile is shared, so a Purdue SSO login
made for one site usually lets the others log in silently. Everything is kept
under ~/.school-mcp, outside the repository.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_HOST = "https://purdue.brightspace.com"
GRADESCOPE = "https://www.gradescope.com"
PURDUE_SSO = ("/d2l/lp/auth/saml/initiate-login?entityId=https://idp.purdue.edu/idp/shibboleth"
              "&target=%2fd2l%2fhome")
LOGIN_TIMEOUT_MS = 5 * 60 * 1000

# Only one browser may hold the profile at a time.
_browser_lock: asyncio.Lock | None = None


def _lock() -> asyncio.Lock:
    global _browser_lock
    if _browser_lock is None:
        _browser_lock = asyncio.Lock()
    return _browser_lock


def config() -> dict:
    """Settings saved by `school-mcp setup` (~/.school-mcp/config.json)."""
    try:
        return json.loads((state_dir() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def host() -> str:
    """Brightspace address: $BRIGHTSPACE_HOST, else the one saved by setup, else Purdue's."""
    h = os.environ.get("BRIGHTSPACE_HOST") or config().get("brightspace_host") or DEFAULT_HOST
    return h.rstrip("/")


def state_dir() -> Path:
    """Where logins and settings live: ~/.school-mcp, or $SCHOOL_MCP_HOME."""
    custom = os.environ.get("SCHOOL_MCP_HOME") or os.environ.get("BRIGHTSPACE_MCP_HOME")
    d = Path(custom) if custom else Path.home() / ".school-mcp"
    if not custom and not d.exists():
        old = Path.home() / ".brightspace-mcp"  # its name before 0.3; keep those logins
        if old.is_dir():
            try:
                old.rename(d)
            except OSError:  # an older copy of the server is using it; try again next time
                return old
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ remote mode
# `school-mcp serve` runs where nobody is sitting (a home server), so a tool call must not open
# a login window. Only the owner's login page (remote.py) may, on a screen they can see.
may_open_window: contextvars.ContextVar[bool] = contextvars.ContextVar("may_open_window", default=False)


def remote() -> bool:
    return os.environ.get("SCHOOL_MCP_REMOTE") == "1"


def files_dir() -> Path:
    """Where remote mode keeps files to submit and downloads: $SCHOOL_MCP_FILES."""
    d = Path(os.environ.get("SCHOOL_MCP_FILES") or state_dir() / "files")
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
    return url.startswith(host() + "/d2l/") and not url.startswith((host() + "/d2l/login", host() + "/d2l/lp/auth/"))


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
    own = os.environ.get("SCHOOL_MCP_BROWSER")  # e.g. /usr/bin/chromium on a Raspberry Pi
    if own:
        return await p.chromium.launch_persistent_context(
            str(profile_dir()), headless=headless, executable_path=own)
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


async def profile_cookies(add: list[dict] | None = None) -> list[dict]:
    """The browser profile's cookies, after adding some (to move a login to another computer)."""
    from playwright.async_api import async_playwright

    async with _lock(), async_playwright() as p:
        ctx = await _open_profile(p, headless=True)
        try:
            if add:
                await ctx.add_cookies(add)
            return await ctx.cookies()
        finally:
            await ctx.close()


async def _wait_silent_sso(page, ok, timeout_ms: int) -> bool:
    """Let SSO's automatic redirects finish. False as soon as a sign-in form wants typing."""
    form = page.locator("input[type=password]:visible, input[name=loginfmt]:visible, "
                        "input[name=j_username]:visible")
    asked = 0
    for _ in range(timeout_ms // 500):
        if ok(page.url):
            return True
        try:
            asked = asked + 1 if await form.count() else 0
        except Exception:  # noqa: BLE001 - the page navigated while we looked
            asked = 0
        if asked >= 4:
            return False
        await page.wait_for_timeout(500)
    return ok(page.url)


async def _login(start: str, cookie_base: str, ok, headless: bool, csrf_js: str | None, site: str,
                 silent_ms: int = 0, auto: bool = True):
    """`auto`: on a server with a saved school password (see signin.py), a quiet login that needs
    typing signs in with it; the user only supplies the Authenticator code."""
    server_call = remote() and not may_open_window.get()
    if not headless and server_call:
        return None
    if headless and server_call and auto:
        from . import signin
        if signin.get_credentials():
            return await signin.run(site, lambda ui: _login_inner(
                start, cookie_base, ok, True, csrf_js, site, silent_ms, ui))
    return await _login_inner(start, cookie_base, ok, headless, csrf_js, site, silent_ms, None)


async def _login_inner(start: str, cookie_base: str, ok, headless: bool, csrf_js: str | None, site: str,
                       silent_ms: int, ui):
    from playwright.async_api import async_playwright

    async with _lock(), async_playwright() as p:
        ctx = await _open_profile(p, headless)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(start, wait_until="domcontentloaded")
            if not ok(page.url):
                if headless:
                    if not silent_ms or not await _wait_silent_sso(page, ok, silent_ms):
                        from . import signin
                        creds = signin.get_credentials() if ui else None
                        if not creds or not await signin.auto_signin(page, creds, ok, ui):
                            return None
                else:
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
    csrf = "() => { try { return localStorage.getItem('XSRF.Token'); } catch (e) { return null; } }"
    s = await _login(f"{host()}/d2l/home", host(), _bs_logged_in, headless, csrf, "brightspace",
                     auto=not is_purdue())  # at Purdue this page is only a campus chooser
    if not s and headless and is_purdue():
        # Purdue's login page only offers a choice of campus; go past it to the campus's sign-in.
        s = await _login(host() + PURDUE_SSO, host(), _bs_logged_in, True, csrf, "brightspace", silent_ms=30_000)
    return s


async def gradescope_login(headless: bool) -> Session | None:
    """Gradescope session from the saved browser profile (see browser_login)."""
    return await _login(
        f"{GRADESCOPE}/account", GRADESCOPE, _gs_logged_in, headless, None, "gradescope"
    )


# ------------------------------------------------------------------ myPurdue
_APPS = "https://apps.mypurdue.purdue.edu"
_SSWIS = "https://sswis.mypurdue.purdue.edu"
# Each myPurdue app keeps its own session, but they all sit behind the same Purdue SSO.
# name -> (base address, page that triggers the sign-in)
MYPURDUE_APPS: dict[str, tuple[str, str]] = {
    "plan": ("https://mypurdueplan.purdue.edu", "/worksheets/WEB31"),        # Degree Works
    "student": (f"{_APPS}/StudentSelfService", "/ssb/studentProfile"),       # Banner
    "registration": (f"{_APPS}/StudentRegistrationSsb",
                     "/ssb/prepareRegistration/prepareRegistration"),        # Banner
    "textbooks": (f"{_SSWIS}/Textbooks", "/myTextbooks"),
    "transfer": (f"{_SSWIS}/PurdueStudentSS", "/transferCreditCourseGuide/"),
    "timetable": ("https://timetable.mypurdue.purdue.edu/Timetabling", "/selectPrimaryRole.do"),
}


def is_purdue() -> bool:
    return host() == DEFAULT_HOST


async def mypurdue_login(app: str, headless: bool) -> Session | None:
    """Session for one myPurdue app from the saved browser profile (see browser_login)."""
    base, page = MYPURDUE_APPS[app]

    def ok(url: str) -> bool:
        return url.startswith(base) and "/login" not in url and "/saml" not in url

    return await _login(base + page, base + "/", ok, headless, None, f"mypurdue_{app}",
                        silent_ms=30_000)
