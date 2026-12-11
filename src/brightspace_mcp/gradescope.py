"""Gradescope client. Gradescope has no public API for students, so this reads the
same HTML pages the site shows you, using your browser login's cookies."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from . import auth
from .client import NotLoggedIn, guess_mime

BASE = auth.GRADESCOPE


class GradescopeError(Exception):
    def __init__(self, status: int, path: str, detail: str = ""):
        super().__init__(f"Gradescope returned {status} for {path}{': ' + detail if detail else ''}")
        self.status = status


def _iso(dt: str | None) -> str | None:
    """'2026-05-02 23:59:00 -0400' -> '2026-05-02T23:59:00-04:00'."""
    if not dt:
        return None
    try:
        return datetime.strptime(dt.strip(), "%Y-%m-%d %H:%M:%S %z").isoformat()
    except ValueError:
        return dt


def _txt(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el else ""


# ------------------------------------------------------------------ parsing
def parse_courses(html: str) -> list[dict]:
    s = BeautifulSoup(html, "html.parser")
    out = []
    for term in s.select(".courseList--term"):
        box_holder = term.find_next_sibling()
        for a in (box_holder.select("a.courseBox") if box_holder else []):
            m = re.search(r"/courses/(\d+)", a.get("href", ""))
            if not m:
                continue
            count = _txt(a.select_one(".courseBox--assignments"))
            out.append({
                "course_id": int(m.group(1)),
                "short_name": _txt(a.select_one(".courseBox--shortname")),
                "name": _txt(a.select_one(".courseBox--name")),
                "term": _txt(term),
                "assignments": count or None,
            })
    return out


def parse_assignments(html: str, course_id: int) -> list[dict]:
    s = BeautifulSoup(html, "html.parser")
    out = []
    for tr in s.select("#assignments-student-table tbody tr"):
        th = tr.find("th")
        if th is None:
            continue
        link = th.find("a")
        aid = sid = None
        if link and link.get("href"):
            m = re.search(r"/assignments/(\d+)(?:/submissions/(\d+))?", link["href"])
            if m:
                aid, sid = int(m.group(1)), m.group(2) and int(m.group(2))
        # Open assignments get a submit button carrying the id instead of a link.
        btn = tr.select_one("[data-assignment-id]")
        if aid is None and btn is not None:
            try:
                aid = int(btn["data-assignment-id"])
            except (KeyError, ValueError):
                pass
        st = tr.select_one(".submissionStatus")
        score = _txt(st.select_one(".submissionStatus--score")) if st else ""
        status = _txt(st.select_one(".submissionStatus--text")) if st else ""
        late = ""
        if st:
            late_el = st.select_one(".submissionStatus--warning, .submissionStatus--lateness")
            late = _txt(late_el)
            if not late:
                rest = _txt(st).replace(score, "").replace(status, "").strip()
                late = rest if "late" in rest.lower() else ""
        dues = tr.select("time.submissionTimeChart--dueDate")
        rel = tr.select_one("time.submissionTimeChart--releaseDate")
        out.append({
            "assignment_id": aid,
            "submission_id": sid,
            "name": _txt(link or th),
            "score": score or None,
            "status": status or ("Graded" if score else None),
            "late": late or None,
            "released": _iso(rel.get("datetime")) if rel else None,
            "due": _iso(dues[0].get("datetime")) if dues else None,
            "late_due": _iso(dues[1].get("datetime")) if len(dues) > 1 else None,
            "can_submit": btn is not None,
            "url": f"{BASE}/courses/{course_id}/assignments/{aid}" if aid else None,
        })
    return out


def react_props(html: str, cls: str) -> dict | None:
    s = BeautifulSoup(html, "html.parser")
    el = s.find(attrs={"data-react-class": cls})
    if not el:
        return None
    try:
        return json.loads(el.get("data-react-props", ""))
    except ValueError:
        return None


def parse_submission(html: str) -> dict | None:
    j = react_props(html, "AssignmentSubmissionViewer")
    if not j:
        return None
    a, sub = j.get("assignment") or {}, j.get("assignment_submission") or {}
    qs = {q["id"]: q for q in j.get("questions") or [] if "id" in q}
    questions = []
    for qs_ in j.get("question_submissions") or []:
        q = qs.get(qs_.get("question_id"), {})
        comments = [e.get("comments") for e in qs_.get("evaluations") or [] if e.get("comments")]
        questions.append({
            "question": q.get("numbered_title") or q.get("title"),
            "score": qs_.get("score"),
            "out_of": q.get("weight"),
            "comments": comments or None,
        })
    questions.sort(key=lambda x: [int(n) if n.isdigit() else n
                                  for n in re.split(r"[.:\s]", str(x["question"] or ""))])
    return {
        "assignment": a.get("title"),
        "format": a.get("submission_format"),
        "due": a.get("due_date"),
        "total_points": a.get("total_points"),
        "score": sub.get("score"),
        "submitted_at": sub.get("created_at"),
        "late": sub.get("lateness_in_words"),
        "status": sub.get("status"),
        "grades_visible": j.get("grades_visible"),
        "regrade_requests_open": a.get("regrade_requests_open"),
        "questions": questions,
    }


def csrf_from(html: str) -> str | None:
    s = BeautifulSoup(html, "html.parser")
    m = s.find("meta", attrs={"name": "csrf-token"})
    return m.get("content") if m else None


# ------------------------------------------------------------------ client
class Gradescope:
    def __init__(self, session: auth.Session | None = None, refresher=None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.session = session if session is not None else auth.Session.load("gradescope")
        self._refresher = refresher or auth.gradescope_login
        self._transport = transport

    async def _refresh(self) -> None:
        for headless in (True, False):
            s = await self._refresher(headless)
            if s and s.cookies:
                self.session = s
                s.save()
                return
        raise NotLoggedIn("Not logged in to Gradescope. Run `brightspace-mcp login gradescope` "
                          "and sign in with Purdue in the window that opens.")

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=BASE, cookies=self.session.cookies if self.session else {},
                                 transport=self._transport, timeout=60, follow_redirects=False)

    async def request(self, method: str, path: str, **kw) -> httpx.Response:
        if not self.session or not self.session.cookies:
            await self._refresh()
        for attempt in (0, 1):
            async with self._client() as c:
                r = await c.request(method, path, **kw)
            to_login = r.status_code in (301, 302, 303) and "/login" in r.headers.get("location", "")
            if (to_login or r.status_code == 401) and attempt == 0:
                await self._refresh()
                continue
            if to_login:
                raise NotLoggedIn("Gradescope login didn't stick; run `brightspace-mcp login gradescope`.")
            return r
        raise AssertionError("unreachable")

    async def page(self, path: str) -> str:
        r = await self.request("GET", path)
        if r.status_code != 200:
            raise GradescopeError(r.status_code, path)
        return r.text

    async def courses(self) -> list[dict]:
        return parse_courses(await self.page("/account"))

    async def assignments(self, course_id: int) -> list[dict]:
        return parse_assignments(await self.page(f"/courses/{course_id}"), course_id)

    async def submission(self, course_id: int, assignment_id: int, submission_id: int | None = None) -> dict:
        path = f"/courses/{course_id}/assignments/{assignment_id}"
        if submission_id:
            path += f"/submissions/{submission_id}"
        r = await self.request("GET", path)
        if r.status_code in (301, 302, 303):  # assignment page usually redirects to your submission
            loc = r.headers.get("location", "")
            r = await self.request("GET", loc.replace(BASE, "") or path)
        if r.status_code != 200:
            raise GradescopeError(r.status_code, path)
        return parse_submission(r.text) or {"note": "No submission page found (nothing submitted yet?)",
                                            "url": BASE + path}

    async def submission_format(self, course_id: int, assignment_id: int) -> str | None:
        try:
            return (await self.submission(course_id, assignment_id)).get("format")
        except GradescopeError:
            return None

    async def submit(self, course_id: int, assignment_id: int, paths: list[Path], method: str) -> dict:
        """method 'pdf' -> one PDF as pdf_attachment; 'files' -> code-style file upload."""
        html = await self.page(f"/courses/{course_id}")
        token = csrf_from(html)
        if not token:
            raise GradescopeError(0, f"/courses/{course_id}", "no CSRF token on the course page")
        data: dict[str, Any] = {"authenticity_token": token}
        if method == "pdf":
            p = paths[0]
            files = [("pdf_attachment", (p.name, p.read_bytes(), "application/pdf"))]
        else:
            data |= {"submission[method]": "upload", "submission[leaderboard_name]": ""}
            files = [("submission[files][]", (p.name, p.read_bytes(), guess_mime(p))) for p in paths]
        path = f"/courses/{course_id}/assignments/{assignment_id}/submissions"
        r = await self.request("POST", path, data=data, files=files,
                               headers={"Accept": "application/json, text/html", "X-CSRF-Token": token})
        loc = r.headers.get("location", "")
        body: Any = None
        try:
            body = r.json()
        except ValueError:
            body = None
        url = (body or {}).get("url") if isinstance(body, dict) else None
        url = url or loc or None
        if r.status_code >= 400:
            raise GradescopeError(r.status_code, path, r.text[:300])
        return {"status": r.status_code, "submission_url": (BASE + url) if url and url.startswith("/") else url}
