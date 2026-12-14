"""Remote mode: `school-mcp serve` on a computer nobody is sitting at, reached over HTTP.

It listens on 127.0.0.1 only and has NO login of its own. Put something that checks who is
asking in front of it (an OAuth gateway, for example), and let only the owner reach /admin/.

What differs from running it on your own computer:
- files to submit, and downloads, live in one folder ($SCHOOL_MCP_FILES) and nothing outside it
  can be read or turned in;
- a tool call never opens a login window. The owner opens one from /admin/login, on the
  server's screen ($SCHOOL_MCP_SCREEN_URL is where they can see it).
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import zipfile
from pathlib import Path
from typing import Any

from . import auth

log = logging.getLogger(__name__)
MAX_TEXT = 60_000
_login_task: asyncio.Task | None = None
_login_result = ""


def resolve(name: str) -> Path | None:
    """A file in the files folder, by name or by the path a tool returned; None for anything else."""
    base = auth.files_dir().resolve()
    try:
        p = (base / name).resolve()
    except (OSError, ValueError):
        return None
    return p if p.parent == base and p.is_file() else None


def _upload_hint() -> str:
    url = os.environ.get("SCHOOL_MCP_FILES_URL")
    return f" The user can upload files at {url}." if url else ""


def not_found(names: list[str]) -> dict:
    return {"error": f"Not in the server's files folder: {names}. See list_files.{_upload_hint()}"}


# ------------------------------------------------------------------ tools
async def list_files() -> Any:
    """Files on the server that can be read or submitted: ones the user uploaded, ones you saved
    with save_text_file, and downloads from Brightspace."""
    found = sorted((p for p in auth.files_dir().iterdir() if p.is_file() and not p.is_symlink()),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return {"files": [{"name": p.name, "bytes": p.stat().st_size} for p in found],
            "upload_at": os.environ.get("SCHOOL_MCP_FILES_URL")}


def _office_text(p: Path) -> str:
    """Text of a .docx or .pptx, one line per paragraph."""
    import html as h
    with zipfile.ZipFile(p) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"word/document\.xml|ppt/slides/slide\d+\.xml", n)]
        names.sort(key=lambda n: int((re.findall(r"\d+", n) or ["0"])[0]))
        out = []
        for i, n in enumerate(names, 1):
            if z.getinfo(n).file_size > 50_000_000:
                raise ValueError("that document is too large to read")
            xml = z.read(n).decode("utf-8", "replace")
            if n.startswith("ppt/"):
                out.append(f"--- slide {i} ---")
            for para in re.split(r"</[wa]:p>", xml):
                text = "".join(re.findall(r"<[wa]:t(?: [^>]*)?>([^<]*)</[wa]:t>", para))
                if text.strip():
                    out.append(h.unescape(text))
    return "\n".join(out)


def _pdf_text(p: Path) -> str:
    from pypdf import PdfReader
    return "\n".join(f"--- page {i} ---\n{page.extract_text()}"
                     for i, page in enumerate(PdfReader(p).pages, 1))


def _read(p: Path) -> str:
    kind = p.suffix.lower()
    if kind == ".pdf":
        return _pdf_text(p)
    if kind in (".docx", ".pptx"):
        return _office_text(p)
    data = p.read_bytes()
    if b"\0" in data[:4096]:
        raise ValueError("this kind of file can't be shown as text")
    return data.decode("utf-8", "replace")


async def read_file(name: str, start: int = 0) -> Any:
    """Text of a file on the server (PDF, Word, PowerPoint, code or plain text). Long files come
    in parts: call again with start = next_start."""
    p = resolve(name)
    if not p:
        return not_found([name])
    try:
        text = await asyncio.to_thread(_read, p)
    except Exception as e:  # noqa: BLE001 - damaged or encrypted documents fail in many ways
        return {"error": f"Couldn't read {p.name}: {str(e)[:200]}"}
    start = max(0, start)
    end = start + MAX_TEXT
    out = {"name": p.name, "text": text[start:end], "next_start": end if end < len(text) else None}
    if not re.sub(r"--- (page|slide) \d+ ---|\s", "", text):
        out["note"] = "No text found; it may be a scan or only pictures."
    return out


async def save_text_file(name: str, content: str, overwrite: bool = False) -> Any:
    """Save text or code as a file on the server, so it can be submitted. Saving is not submitting."""
    from .server import _safe_name
    p = auth.files_dir() / _safe_name(name)
    if p.is_symlink() or (p.exists() and not overwrite):
        return {"error": f"{p.name} already exists. Pass overwrite=true to replace it."}
    p.write_text(content, encoding="utf-8", newline="")
    return {"name": p.name, "bytes": p.stat().st_size}


# ------------------------------------------------------------------ logins
async def check() -> dict[str, bool]:
    """Whether each site works right now, renewing its session quietly if it can."""
    from .mypurdue import App
    from .server import bs, gs

    async def ok(coro) -> bool:
        try:
            await coro
            return True
        except Exception as e:  # noqa: BLE001 - any failure means the site can't be used
            log.info("login check: %s", type(e).__name__)
            return False
    out = {"brightspace": await ok(bs().whoami()), "gradescope": await ok(gs().courses())}
    if auth.is_purdue():
        base, page = auth.MYPURDUE_APPS["plan"]
        out["mypurdue"] = await ok(App("plan").request("GET", page))
    return out


async def _login_all() -> None:
    global _login_result
    auth.may_open_window.set(True)  # this task only
    from .mypurdue import login_all
    done, missed = [], []
    sites = [("Brightspace", auth.browser_login), ("Gradescope", auth.gradescope_login)]
    for name, login in sites:
        try:
            s = await login(headless=True) or await login(headless=False)
        except Exception as e:  # noqa: BLE001 - closed window, timeout, site down
            log.info("%s login: %s", name, type(e).__name__)
            s = None
        if s and s.cookies:
            s.save()
        (done if s and s.cookies else missed).append(name)
    if auth.is_purdue():
        try:
            apps = await login_all()
        except Exception as e:  # noqa: BLE001
            log.info("myPurdue login: %s", type(e).__name__)
            apps = []
        (done if len(apps) == len(auth.MYPURDUE_APPS) else missed).append("myPurdue")
    _login_result = (f"Signed in to {', '.join(done)}. " if done else "") + \
                    (f"Not finished: {', '.join(missed)}." if missed else "")


def _page(body: str, refresh: bool = False):
    from starlette.responses import HTMLResponse
    return HTMLResponse(
        "<!doctype html><html lang=en><meta name=viewport content='width=device-width'>"
        + ("<meta http-equiv=refresh content=5>" if refresh else "")
        + "<title>School sign-in</title><style>body{font:16px/1.5 system-ui;max-width:34rem;margin:3rem auto;"
          f"padding:0 1rem}}button{{font:inherit;padding:.5rem .8rem}}</style><h1>School sign-in</h1>{body}")


def register(mcp) -> None:
    from starlette.requests import Request
    from starlette.responses import JSONResponse, RedirectResponse

    for fn in (list_files, read_file, save_text_file):
        mcp.tool()(fn)

    @mcp.custom_route("/admin/login", methods=["GET", "POST"])
    async def login_page(req: Request):
        global _login_task, _login_result
        running = _login_task is not None and not _login_task.done()
        if req.method == "POST":
            if not running:
                _login_result = ""
                _login_task = asyncio.create_task(_login_all())
            return RedirectResponse("login", 303)
        screen = html.escape(os.environ.get("SCHOOL_MCP_SCREEN_URL", ""))
        link = f"<p><a href='{screen}' target=_blank rel=noopener>Open the server's screen</a></p>" if screen else ""
        if running:
            return _page("<p>A browser is open on the server. Finish the Purdue sign-in there; each site "
                         f"waits up to 5 minutes.</p>{link}", refresh=True)
        return _page(f"<p>{html.escape(_login_result)}</p><p>Opens a browser on the server, where you sign in "
                     "and approve it in Microsoft Authenticator.</p><form method=post><button>Start sign-in</button></form>")

    @mcp.custom_route("/status", methods=["GET"])
    async def status(req: Request):
        if _login_task is not None and not _login_task.done():
            return JSONResponse({"signing_in": True})
        return JSONResponse(await check())


def serve(mcp, port: int) -> None:
    # Request lines would put file names in the log. uvicorn keeps filters when it sets up its logger.
    logging.getLogger("uvicorn.access").addFilter(lambda _: False)
    mcp.run("streamable-http", host="127.0.0.1", port=port, stateless_http=True, json_response=True)
