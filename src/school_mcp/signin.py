"""Sign in without a person at the keyboard: for `school-mcp serve` on a server you reach from a phone.

The owner saves their school username and password once, in a file only the server's user can
read (`school-mcp credentials`). When a session has expired, a tool call types them into the
Microsoft sign-in page in the background and asks for the 6-digit code from the Authenticator
app, in the tool's reply. The user sends the code to Claude, which hands it to `enter_code`.
If the account doesn't offer a code, it falls back to the number to enter in the app.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys

from mcp.server.mcpserver.exceptions import ToolError

APPROVAL_WAIT_S = 150
log = logging.getLogger(__name__)

_pending: dict[str, asyncio.Task] = {}
_numbers: dict[str, str] = {}  # site -> Authenticator number, or "code" while a code is wanted
_seen: dict[str, asyncio.Event] = {}
_code_futs: dict[str, asyncio.Future] = {}


class LoginPrompt(ToolError):
    """Sign-in needs something from the user; the message says what. A ToolError, because the
    SDK shows the model only those messages (any other exception is reported without its text)."""


class ApprovalNeeded(LoginPrompt):
    pass


class AutoSignInFailed(LoginPrompt):
    pass


# ------------------------------------------------------------------ saved sign-in
def _file():
    from .auth import state_dir
    return state_dir() / "credentials.json"


def get_credentials() -> tuple[str, str] | None:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    u, p = d.get("username"), d.get("password")
    return (u, p) if u and p else None


def save_credentials(username: str, password: str) -> None:
    p = _file()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"username": username, "password": password}, f)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def clear_credentials() -> None:
    try:
        _file().unlink()
    except OSError:
        pass


def credentials_main(args: list[str]) -> int:
    """`school-mcp credentials [--clear]`"""
    if "--clear" in args:
        clear_credentials()
        print("Saved sign-in removed.")
        return 0
    import getpass
    try:
        user = input("School sign-in (e.g. you@purdue.edu): ").strip()
        pw = getpass.getpass("Password (kept in a file only this user can read): ")
    except (EOFError, KeyboardInterrupt):
        return 1
    if not user or not pw:
        print("Nothing saved.")
        return 1
    save_credentials(user, pw)
    print("Saved. When a session expires the server signs in by itself and asks for your "
          "Authenticator code in the chat.")
    return 0


# ------------------------------------------------------------------ the page
async def _type_and_submit(page, field, text: str) -> None:
    """Type like a person (Microsoft's page ignores a pasted value), then press its Next/Sign in button."""
    await page.wait_for_load_state("domcontentloaded")
    f = page.locator(field).first
    await f.click()
    await f.fill("")
    await f.press_sequentially(text, delay=30)
    await page.wait_for_timeout(300)
    button = page.locator("#idSIButton9:visible")
    if await button.count():
        await button.first.click()
    else:
        await f.press("Enter")
    await page.wait_for_timeout(1500)  # let the page move on before we look for an error again


async def _progress(page, step: str) -> None:
    """Log each new step and keep the latest screenshot, so a stuck sign-in can be looked at."""
    try:
        from urllib.parse import urlsplit
        u = urlsplit(page.url)
        log.warning("auto sign-in: %s at %s%s", step, u.netloc, u.path)
        shot = _file().with_name("signin-progress.png")
        await page.screenshot(path=str(shot))
        os.chmod(shot, 0o600)
    except Exception:  # noqa: BLE001
        pass


async def _fail(page, reason: str) -> bool:
    """Say where the sign-in got stuck (address without its query, no typed text) and keep a
    screenshot in the state folder, so a page we don't know can be fixed."""
    try:
        from urllib.parse import urlsplit
        u = urlsplit(page.url)
        log.warning("auto sign-in stopped (%s) at %s%s", reason, u.netloc, u.path)
        shot = _file().with_name("signin-failed.png")
        await page.screenshot(path=str(shot))
        os.chmod(shot, 0o600)
    except Exception:  # noqa: BLE001 - diagnostics must never hide the real failure
        pass
    return False


async def auto_signin(page, creds: tuple[str, str], ok, ui, timeout_ms: int = APPROVAL_WAIT_S * 1000) -> bool:
    """Type the saved username/password into Microsoft's sign-in pages, switch to the Authenticator
    *code* option (falling back to the approve-a-number push), accept "stay signed in", and wait
    until `ok(url)`. False if the page never shows a form we know, or rejects what we typed."""
    user, pw = creds
    typed_user = typed_pw = kmsi = other = retried = False
    announced = None
    user_f = "input[name=loginfmt]:visible, input[name=j_username]:visible, input[name=username]:visible"
    pass_f = "input[name=passwd]:visible, input[type=password]:visible"
    otp_f = "#idTxtBx_SAOTCC_OTC:visible, input[name=otc]:visible"
    idle = 0
    last = None
    for _ in range(timeout_ms // 500):
        if ok(page.url):
            return True
        try:
            where = (page.url.split("?")[0], typed_user, typed_pw, other, kmsi)
            if where != last:
                last = where
                await _progress(page, f"user={typed_user} pass={typed_pw} other={other} kmsi={kmsi}")
            sign = page.locator("#idRichContext_DisplaySign:visible")
            if await page.locator("#usernameError:visible, #passwordError:visible").count():
                if typed_user and not typed_pw and not retried:
                    retried, typed_user = True, False  # the page lost the username: type it once more
                    await page.wait_for_timeout(1000)
                    continue
                return await _fail(page, "username or password rejected")
            if await page.locator(otp_f).count():
                idle = 0
                code = await ui.code()
                f = page.locator(otp_f).first
                await f.fill(code)
                await f.press("Enter")
                await page.wait_for_timeout(2000)
                if await page.locator("#idSpan_SAOTCC_Error_OTC:visible").count():
                    return await _fail(page, "code rejected")
            elif await page.locator("[data-value=PhoneAppOTP]:visible").count():
                await page.locator("[data-value=PhoneAppOTP]").first.click()
            elif other and await page.locator("[data-value=PhoneAppNotification]:visible").count():
                await page.locator("[data-value=PhoneAppNotification]").first.click()
            elif await sign.count():
                idle = 0
                if not other and await page.locator("#signInAnotherWay:visible").count():
                    await page.locator("#signInAnotherWay").click()
                    other = True
                else:
                    n = (await sign.first.inner_text()).strip()
                    if n and n != announced:
                        announced = n
                        ui.number(n)
            elif await page.locator(pass_f).count():
                idle = 0
                if not typed_pw:
                    await _type_and_submit(page, pass_f, pw)
                    typed_pw = True
            elif await page.locator(user_f).count():
                idle = 0
                if not typed_user:
                    await _type_and_submit(page, user_f, user)
                    typed_user = True
            elif not kmsi and await page.locator("#KmsiCheckboxField:visible").count():
                idle = 0
                await page.locator("#KmsiCheckboxField").check()  # fewer prompts next time
                await page.locator("#idSIButton9").click()
                kmsi = True
            else:
                idle += 1
        except asyncio.TimeoutError:
            return await _fail(page, "no code given in time")
        except Exception:  # noqa: BLE001 - the page navigated while we looked
            idle += 1
        if idle >= 40 and not (typed_user or typed_pw):  # 20 s on a page with no form we know
            return await _fail(page, "no sign-in form we know")
        await page.wait_for_timeout(500)
    return ok(page.url) or await _fail(page, "timed out")


# ------------------------------------------------------------------ talking to the user
class ConsoleUI:
    """A person is at the console."""

    def number(self, n: str) -> None:
        print(f"Approve the sign-in: enter {n} in Microsoft Authenticator.", file=sys.stderr, flush=True)

    async def code(self) -> str:
        return (await asyncio.to_thread(input, "Authenticator 6-digit code: ")).strip()


class _ServerUI:
    """Claude is driving: results go back in the tool reply, not to a console."""

    def __init__(self, site: str, seen: asyncio.Event):
        self.site, self.seen = site, seen

    def number(self, n: str) -> None:
        _numbers[self.site] = n
        self.seen.set()

    async def code(self) -> str:
        fut = _code_futs[self.site] = asyncio.get_running_loop().create_future()
        _numbers[self.site] = "code"
        self.seen.set()
        return await asyncio.wait_for(fut, APPROVAL_WAIT_S)


_FAILED = ("Automatic sign-in didn't work (wrong password, or the code was wrong or expired). "
           "Run `school-mcp credentials` on the server to save the password again, or sign in "
           "from the owner's computer.")


def _prompt_error() -> ApprovalNeeded:
    site = next(iter(_numbers))
    if _numbers[site] == "code":
        return ApprovalNeeded(
            "Sign-in needs the user's Microsoft Authenticator code. Ask them for the 6-digit code "
            "for their school account, pass it to the enter_code tool exactly as given, then retry "
            "this request.")
    return ApprovalNeeded(
        f"Tell the user to open Microsoft Authenticator and enter the number {_numbers[site]} to "
        "approve the sign-in, then retry this request.")


async def run(site: str, start):
    """Run `start(ui)` (a sign-in) in the background. Returns its Session, or raises LoginPrompt
    saying what the user must do; the sign-in keeps going and a retry picks up its result."""
    task = _pending.get(site)
    if task is None:
        seen = _seen[site] = asyncio.Event()
        _numbers.pop(site, None)
        log.warning("sign-in started for %s", site)
        # Never let a stuck browser hold the sign-in (and the browser lock) forever.
        task = _pending[site] = asyncio.ensure_future(
            asyncio.wait_for(start(_ServerUI(site, seen)), APPROVAL_WAIT_S + 120))
    if not task.done() and _numbers.get(site) == "code":
        raise _prompt_error()  # already waiting on the user
    waiter = asyncio.ensure_future(_seen[site].wait())
    try:
        # First call: wait for the prompt to appear. Retry after a number approval: wait for sign-in.
        await asyncio.wait({task, waiter} if site not in _numbers else {task},
                           timeout=60 if site not in _numbers else APPROVAL_WAIT_S,
                           return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiter.cancel()
    if task.done():
        _pending.pop(site, None)
        _numbers.pop(site, None)
        _code_futs.pop(site, None)
        try:
            s = task.result()
        except asyncio.TimeoutError:
            s = None
        if s is None:
            raise AutoSignInFailed(_FAILED)
        return s
    if _numbers:
        raise _prompt_error()
    raise ApprovalNeeded("Still signing in; wait a few seconds and retry this request.")


async def enter_code(code: str) -> str:
    """Finish a school sign-in that asked for a Microsoft Authenticator code. When a tool says it
    needs the code, ask the user for the 6-digit code from their Authenticator app, pass it here
    exactly as given, then retry the original request. Use it only for that."""
    waiting = [s for s, f in _code_futs.items() if not f.done()]
    if not waiting:
        return "Nothing is waiting for a code right now. Retry the request and I'll sign in."
    for s in waiting:
        _code_futs[s].set_result(code.strip().replace(" ", ""))
    tasks = [_pending[s] for s in waiting if s in _pending]
    if tasks:
        await asyncio.wait(tasks, timeout=60)
    if all(t.done() and not t.exception() and t.result() for t in tasks):
        return "Signed in. Retry the original request."
    return "The code didn't get in (wrong or expired). Retry the request to get a fresh prompt, then send the new code."
