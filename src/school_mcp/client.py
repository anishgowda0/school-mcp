"""Thin async client for the Brightspace (D2L) Valence REST API, cookie-authenticated."""
from __future__ import annotations

import json
import os
import mimetypes
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from . import auth

# Used if /d2l/api/versions/ can't be read.
FALLBACK_VERSIONS = {"lp": "1.43", "le": "1.74"}


class NotLoggedIn(Exception):
    def __str__(self) -> str:
        if auth.remote():  # nobody can run a command or see a window there
            url = os.environ.get("SCHOOL_MCP_LOGIN_URL")
            return "The Purdue sign-in on the server has expired. The user needs to sign in again" + \
                (f" at {url}." if url else " on the server.")
        return super().__str__()


class BrightspaceError(Exception):
    def __init__(self, status: int, path: str, body: str):
        super().__init__(f"Brightspace returned {status} for {path}: {body[:500]}")
        self.status = status


def build_submission(
    comment: str, files: list[tuple[str, bytes, str]], boundary: str | None = None
) -> tuple[bytes, str]:
    """Build the multipart/mixed body Valence wants for a dropbox submission.

    First part: a JSON RichText block with the comment. Then one part per file.
    Returns (body, content_type).
    """
    boundary = boundary or f"bsmcp{uuid.uuid4().hex}"
    crlf = b"\r\n"
    out = bytearray()
    out += b"--" + boundary.encode() + crlf
    out += b"Content-Type: application/json" + crlf + crlf
    out += json.dumps({"Text": comment or "", "Html": None}).encode() + crlf
    for name, data, mime in files:
        safe = name.replace('"', "_")
        out += b"--" + boundary.encode() + crlf
        out += f'Content-Disposition: form-data; name=""; filename="{safe}"'.encode() + crlf
        out += f"Content-Type: {mime}".encode() + crlf + crlf
        out += data + crlf
    out += b"--" + boundary.encode() + b"--" + crlf
    return bytes(out), f"multipart/mixed; boundary={boundary}"


def filename_from(content_disposition: str) -> str | None:
    """File name from a Content-Disposition header; Brightspace percent-encodes it."""
    m = re.search(r"filename\*\s*=\s*(?:[\w-]+)?''([^;]+)", content_disposition, re.I)
    if not m:
        m = re.search(r'filename\s*=\s*"?([^";]+)"?', content_disposition, re.I)
    return unquote(m.group(1).strip()) if m else None


def parse_dropbox_status(html: str) -> dict[int, dict]:
    """Submission status per assignment from Brightspace's own assignments page.

    The Valence API refuses to show students their submissions, but the page they
    see lists "1 Submission, 1 File" / "Not Submitted" and the score for each one.
    """
    from bs4 import BeautifulSoup

    out: dict[int, dict] = {}
    for tr in BeautifulSoup(html, "html.parser").select("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        link = tr.find("a", href=re.compile(r"[?&]db=\d+"))
        if len(cells) < 2 or link is None:
            continue
        fid = int(re.search(r"[?&]db=(\d+)", link["href"]).group(1))
        status = re.sub(r"\s+", " ", cells[1].get_text(" ", strip=True)).strip()
        m = re.search(r"(\d+) Submissions?", status)
        score = None
        if len(cells) > 2:
            score = re.sub(r"\s+", " ", cells[2].get_text(" ", strip=True)).strip()
            score = re.sub(r"^-\s*/\s*[\d.]+\s*-?$", "", score).strip() or None  # "- / 300 -" = not graded
        out[fid] = {
            "submitted": bool(m) and int(m.group(1)) > 0,
            "submissions": int(m.group(1)) if m else 0,
            "completion": status or None,
            "score": score,
        }
    return out


def guess_mime(path: str | Path) -> str:
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


Refresher = Callable[[bool], Awaitable["auth.Session | None"]]


class Brightspace:
    def __init__(
        self,
        base_url: str | None = None,
        session: auth.Session | None = None,
        refresher: Refresher | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base = (base_url or auth.host()).rstrip("/")
        self.session = session if session is not None else auth.Session.load()
        self._refresher = refresher or auth.browser_login
        self._transport = transport
        self._versions: dict[str, str] | None = None

    # ---- session -------------------------------------------------------
    async def _refresh(self) -> None:
        """Get a fresh session: quietly first, then with a visible login window."""
        for headless in (True, False):
            s = await self._refresher(headless)
            if s and s.cookies:
                self.session = s
                s.save()
                return
        raise NotLoggedIn(
            "Not logged in to Brightspace. Run `school-mcp login` and finish the "
            "school sign-in in the window that opens."
        )

    def _client(self) -> httpx.AsyncClient:
        cookies = self.session.cookies if self.session else {}
        return httpx.AsyncClient(
            base_url=self.base,
            cookies=cookies,
            transport=self._transport,
            timeout=60,
            follow_redirects=False,
            headers={"Accept": "application/json"},
        )

    async def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        if not self.session or not self.session.cookies:
            await self._refresh()
        for attempt in (0, 1):
            headers = dict(kw.pop("headers", {}) or {})
            if method != "GET" and self.session and self.session.csrf:
                headers["X-Csrf-Token"] = self.session.csrf
            async with self._client() as c:
                r = await c.request(method, path, headers=headers, **kw)
            suspect = r.status_code in (401, 403) or (
                300 <= r.status_code < 400 and "login" in r.headers.get("location", "").lower()
            )
            # A 403 is often just "you can't see this here" (e.g. no grades in a
            # non-course org unit). Only log in again if the session itself is dead.
            if suspect and attempt == 0 and not await self._session_alive():
                kw["headers"] = headers
                await self._refresh()
                continue
            if r.status_code >= 400 or 300 <= r.status_code < 400:
                raise BrightspaceError(r.status_code, path, r.text)
            return r
        raise AssertionError("unreachable")

    async def _session_alive(self) -> bool:
        try:
            async with self._client() as c:
                r = await c.get(f"/d2l/api/lp/{(await self.versions())['lp']}/users/whoami")
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def get(self, path: str, **params: Any) -> Any:
        r = await self.request("GET", path, params={k: v for k, v in params.items() if v is not None})
        return r.json() if r.content else None

    # ---- versions ------------------------------------------------------
    async def versions(self) -> dict[str, str]:
        if self._versions is None:
            found = dict(FALLBACK_VERSIONS)
            try:
                async with self._client() as c:
                    r = await c.get("/d2l/api/versions/")
                if r.status_code == 200:
                    for p in r.json():
                        code = p.get("ProductCode")
                        if code in found and p.get("LatestVersion"):
                            found[code] = p["LatestVersion"]
            except (httpx.HTTPError, ValueError):
                pass
            self._versions = found
        return self._versions

    async def lp(self, path: str) -> str:
        return f"/d2l/api/lp/{(await self.versions())['lp']}{path}"

    async def le(self, path: str) -> str:
        return f"/d2l/api/le/{(await self.versions())['le']}{path}"

    # ---- reads ---------------------------------------------------------
    async def whoami(self) -> Any:
        return await self.get(await self.lp("/users/whoami"))

    async def my_courses(self, active_only: bool = True) -> list[dict]:
        items: list[dict] = []
        bookmark = None
        path = await self.lp("/enrollments/myenrollments/")
        while True:
            page = await self.get(path, orgUnitTypeId=3, bookmark=bookmark)
            items += page.get("Items", [])
            info = page.get("PagingInfo") or {}
            if not info.get("HasMoreItems"):
                break
            bookmark = info.get("Bookmark")
        out = []
        for it in items:
            ou, acc = it.get("OrgUnit", {}), it.get("Access", {})
            if active_only and not (acc.get("IsActive") and acc.get("CanAccess", True)):
                continue
            out.append({
                "org_unit_id": ou.get("Id"),
                "name": ou.get("Name"),
                "code": ou.get("Code"),
                "start": acc.get("StartDate"),
                "end": acc.get("EndDate"),
                "last_accessed": acc.get("LastAccessed"),
            })
        return out

    async def dropbox_folders(self, ou: int) -> list[dict]:
        return await self.get(await self.le(f"/{ou}/dropbox/folders/"))

    async def dropbox_folder(self, ou: int, folder_id: int) -> dict:
        return await self.get(await self.le(f"/{ou}/dropbox/folders/{folder_id}"))

    async def dropbox_status(self, ou: int) -> dict[int, dict]:
        r = await self.request(
            "GET", "/d2l/lms/dropbox/user/folders_list.d2l",
            params={"ou": ou, "isprv": 0}, headers={"Accept": "text/html"},
        )
        return parse_dropbox_status(r.text)

    async def my_grades(self, ou: int) -> Any:
        return await self.get(await self.le(f"/{ou}/grades/values/myGradeValues/"))

    async def final_grade(self, ou: int) -> Any:
        try:
            return await self.get(await self.le(f"/{ou}/grades/final/values/myGradeValue"))
        except BrightspaceError as e:
            if e.status == 404:
                return None
            raise

    async def news(self, ou: int) -> Any:
        return await self.get(await self.le(f"/{ou}/news/"))

    async def content_toc(self, ou: int) -> Any:
        return await self.get(await self.le(f"/{ou}/content/toc"))

    async def my_events(self, org_unit_ids: list[int], start: str, end: str) -> list[dict]:
        """Calendar events in the given courses (Valence needs the list of org units)."""
        path = await self.le("/calendar/events/myEvents/")
        out: list[dict] = []
        for i in range(0, len(org_unit_ids), 50):
            ids = ",".join(str(x) for x in org_unit_ids[i:i + 50])
            bookmark = None
            for _ in range(20):
                page = await self.get(path, orgUnitIdsCSV=ids, startDateTime=start,
                                      endDateTime=end, bookmark=bookmark)
                out += page.get("Objects", [])
                nxt = page.get("Next")
                bookmark = (parse_qs(urlparse(nxt).query).get("bookmark") or [None])[0] if nxt else None
                if not bookmark:
                    break
        return out

    async def download(self, path: str) -> tuple[bytes, str | None]:
        r = await self.request("GET", path)
        return r.content, filename_from(r.headers.get("content-disposition", ""))

    async def topic_file(self, ou: int, topic_id: int) -> tuple[bytes, str | None]:
        return await self.download(await self.le(f"/{ou}/content/topics/{topic_id}/file"))

    async def folder_attachment(self, ou: int, folder_id: int, file_id: int) -> tuple[bytes, str | None]:
        return await self.download(
            await self.le(f"/{ou}/dropbox/folders/{folder_id}/attachments/{file_id}")
        )

    # ---- write (submission) -------------------------------------------
    async def submit(self, ou: int, folder_id: int, comment: str, paths: list[Path]) -> Any:
        files = [(p.name, p.read_bytes(), guess_mime(p)) for p in paths]
        body, ctype = build_submission(comment, files)
        r = await self.request(
            "POST",
            await self.le(f"/{ou}/dropbox/folders/{folder_id}/submissions/mysubmissions/"),
            content=body,
            headers={"Content-Type": ctype},
        )
        try:
            return r.json() if r.content else {"status": r.status_code}
        except ValueError:
            return {"status": r.status_code, "body": r.text[:500]}
