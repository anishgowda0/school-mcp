"""MCP server exposing Brightspace to Claude."""
from __future__ import annotations

import asyncio
import hashlib
import html
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import auth
from .client import Brightspace, BrightspaceError, NotLoggedIn

mcp = MCPServer("brightspace")
_bs: Brightspace | None = None


def bs() -> Brightspace:
    global _bs
    if _bs is None:
        _bs = Brightspace()
    return _bs


def _text(rich: Any, limit: int = 4000) -> str | None:
    """Plain text from a Valence RichText {Text, Html} block."""
    if not rich:
        return None
    if isinstance(rich, str):
        t = rich
    else:
        t = rich.get("Text") or ""
        if not t and rich.get("Html"):
            t = html.unescape(re.sub(r"<[^>]+>", " ", rich["Html"]))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit] + ("..." if len(t) > limit else "") if t else None


def _folder_summary(f: dict) -> dict:
    avail = f.get("Availability") or {}
    return {
        "folder_id": f.get("Id"),
        "name": f.get("Name"),
        "due": f.get("DueDate"),
        "end": avail.get("EndDate"),
        "hidden": f.get("IsHidden"),
        "group": f.get("GroupTypeId") is not None,
        "attachments": [
            {"file_id": a.get("FileId"), "name": a.get("FileName"), "size": a.get("Size")}
            for a in f.get("Attachments") or []
        ],
    }


SUBMISSION_TYPES = {0: "file", 1: "text", 2: "on paper", 3: "observed in person"}


def _submission_rules(f: dict) -> dict:
    return {
        "submission_type": SUBMISSION_TYPES.get(f.get("SubmissionType"), f.get("SubmissionType")),
        "allowable_file_type_code": f.get("AllowableFileType"),
        "custom_file_types": f.get("CustomAllowableFileTypes"),
        "submissions_rule_code": f.get("SubmissionsRule"),
    }


def _closed(f: dict) -> bool:
    end = (f.get("Availability") or {}).get("EndDate")
    return bool(end) and end < datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


async def _run(coro):
    try:
        return await coro
    except NotLoggedIn as e:
        return {"error": str(e)}
    except BrightspaceError as e:
        return {"error": str(e)}


# ---------------------------------------------------------------- reads
@mcp.tool()
async def list_courses(include_inactive: bool = False) -> Any:
    """Your Brightspace courses with their org_unit_id (needed by the other tools).

    Courses running this term come first (current=true); then other pages you can open,
    most recently visited first.
    """
    async def go():
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        cs = await bs().my_courses(active_only=not include_inactive)
        for c in cs:
            c["current"] = bool(c["start"] and c["end"] and c["start"] <= now <= c["end"])
        cs.sort(key=lambda c: c["last_accessed"] or "", reverse=True)
        cs.sort(key=lambda c: not c["current"])  # stable: keeps recency order within each group
        return cs
    return await _run(go())


@mcp.tool()
async def list_assignments(org_unit_id: int) -> Any:
    """Assignments (dropbox folders) in a course: id, name, due date, attachments."""
    async def go():
        return [_folder_summary(f) for f in await bs().dropbox_folders(org_unit_id)]
    return await _run(go())


@mcp.tool()
async def get_assignment(org_unit_id: int, folder_id: int) -> Any:
    """One assignment's full instructions, due date, attachments and submission settings.

    (Brightspace doesn't let students read their past submissions through the API;
    check the assignment page for those.)
    """
    async def go():
        f = await bs().dropbox_folder(org_unit_id, folder_id)
        out = _folder_summary(f)
        out["instructions"] = _text(f.get("CustomInstructions"), 20000)
        out.update(_submission_rules(f))
        out["score_out_of"] = (f.get("Assessment") or {}).get("ScoreDenominator")
        out["links"] = [
            {"name": l.get("LinkName"), "url": l.get("Href")} for l in f.get("LinkAttachments") or []
        ]
        return out
    return await _run(go())


@mcp.tool()
async def grades(org_unit_id: int) -> Any:
    """Your grade items and the final grade (if released) for a course."""
    async def go():
        items = await bs().my_grades(org_unit_id)
        rows = [
            {
                "name": g.get("GradeObjectName"),
                "points": g.get("PointsNumerator"),
                "out_of": g.get("PointsDenominator"),
                "display": g.get("DisplayedGrade"),
                "weighted": g.get("WeightedNumerator"),
                "weighted_out_of": g.get("WeightedDenominator"),
                "comments": _text(g.get("Comments"), 1000),
            }
            for g in items or []
        ]
        final = await bs().final_grade(org_unit_id)
        return {"items": rows, "final": final and final.get("DisplayedGrade")}
    return await _run(go())


@mcp.tool()
async def announcements(org_unit_id: int, limit: int = 10) -> Any:
    """Recent course announcements, newest first."""
    async def go():
        items = await bs().news(org_unit_id) or []
        items.sort(key=lambda n: n.get("StartDate") or "", reverse=True)
        return [
            {"title": n.get("Title"), "date": n.get("StartDate"), "body": _text(n.get("Body"))}
            for n in items[:limit]
        ]
    return await _run(go())


def _toc(modules: list[dict]) -> list[dict]:
    out = []
    for m in modules or []:
        out.append({
            "module": m.get("Title"),
            "module_id": m.get("ModuleId"),
            "topics": [
                {"topic_id": t.get("TopicId"), "title": t.get("Title"),
                 "type": t.get("TypeIdentifier"), "url": t.get("Url")}
                for t in m.get("Topics") or []
            ],
            "modules": _toc(m.get("Modules") or []),
        })
    return out


@mcp.tool()
async def course_content(org_unit_id: int) -> Any:
    """Course content outline: modules and topics (files, links) with topic_ids."""
    async def go():
        toc = await bs().content_toc(org_unit_id)
        return _toc((toc or {}).get("Modules") or [])
    return await _run(go())


@mcp.tool()
async def upcoming(days: int = 14) -> Any:
    """Calendar events (due dates, exams) across all courses for the next N days."""
    async def go():
        now = datetime.now(timezone.utc)
        fmt = "%Y-%m-%dT%H:%M:%S.000Z"
        courses = {c["org_unit_id"]: c["name"] for c in await bs().my_courses()}
        items = await bs().my_events(
            list(courses), now.strftime(fmt), (now + timedelta(days=days)).strftime(fmt)
        )
        items.sort(key=lambda e: e.get("StartDateTime") or "")
        return [
            {"title": e.get("Title"), "course": courses.get(e.get("OrgUnitId"), e.get("OrgUnitId")),
             "start": e.get("StartDateTime"), "end": e.get("EndDateTime"),
             "description": _text(e.get("Description"), 500),
             "link": e.get("CalendarEventViewUrl")}
            for e in items
        ]
    return await _run(go())


def _downloads() -> Path:
    d = Path.home() / "Downloads" / "brightspace"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "file"


@mcp.tool()
async def download_file(
    org_unit_id: int,
    topic_id: int | None = None,
    folder_id: int | None = None,
    file_id: int | None = None,
) -> Any:
    """Save a course file to ~/Downloads/brightspace and return its path.

    Give topic_id for a content topic, or folder_id + file_id for an assignment attachment.
    """
    async def go():
        if topic_id is not None:
            data, name = await bs().topic_file(org_unit_id, topic_id)
            name = name or f"topic-{topic_id}"
        elif folder_id is not None and file_id is not None:
            data, name = await bs().folder_attachment(org_unit_id, folder_id, file_id)
            name = name or f"attachment-{file_id}"
        else:
            return {"error": "Give topic_id, or folder_id and file_id."}
        path = _downloads() / _safe_name(name)
        path.write_bytes(data)
        return {"path": str(path), "bytes": len(data)}
    return await _run(go())


# ---------------------------------------------------------------- submit
def _confirm_token(org_unit_id: int, folder_id: int, comment: str, paths: list[Path]) -> str:
    h = hashlib.sha256(f"{org_unit_id}|{folder_id}|{comment}".encode())
    for p in paths:
        st = p.stat()
        h.update(f"|{p.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode())
    return h.hexdigest()[:12]


@mcp.tool()
async def submit_assignment(
    org_unit_id: int,
    folder_id: int,
    file_paths: list[str],
    comment: str = "",
    confirm_token: str | None = None,
) -> Any:
    """Turn in files to an assignment. Two steps, so nothing is submitted by accident.

    1. Call WITHOUT confirm_token: returns a preview (course, assignment, due date, files,
       comment) and a confirm_token. Nothing is submitted. Show the preview to the user.
    2. Only after the user explicitly says to submit, call again with the same arguments
       and that confirm_token. Changing any file or argument invalidates the token.
    """
    paths = [Path(p).expanduser() for p in file_paths]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        return {"error": f"Files not found: {missing}"}
    if not paths:
        return {"error": "No files given."}

    async def go():
        folder = await bs().dropbox_folder(org_unit_id, folder_id)
        if folder.get("SubmissionType", 0) != 0:
            kind = SUBMISSION_TYPES.get(folder.get("SubmissionType"), folder.get("SubmissionType"))
            return {"submitted": False,
                    "error": f"'{folder.get('Name')}' takes {kind} submissions, not file uploads."}
        token = _confirm_token(org_unit_id, folder_id, comment, paths)
        if confirm_token != token:
            courses = {c["org_unit_id"]: c["name"] for c in await bs().my_courses(False)}
            warnings = []
            if _closed(folder):
                warnings.append("This assignment's end date has passed; Brightspace will "
                                "probably refuse the submission.")
            return {
                "submitted": False,
                "preview": {
                    "course": courses.get(org_unit_id, org_unit_id),
                    "assignment": folder.get("Name"),
                    "due": folder.get("DueDate"),
                    "closes": (folder.get("Availability") or {}).get("EndDate"),
                    **_submission_rules(folder),
                    "files": [{"name": p.name, "bytes": p.stat().st_size} for p in paths],
                    "comment": comment,
                    "warnings": warnings,
                },
                "confirm_token": token,
                "note": (
                    "Nothing was submitted. Show this preview to the user and call again "
                    "with confirm_token only if they say to submit."
                    if confirm_token is None
                    else "confirm_token did not match these files/arguments; nothing was submitted."
                ),
            }
        result = await bs().submit(org_unit_id, folder_id, comment, paths)
        return {"submitted": True, "assignment": folder.get("Name"), "result": result}
    return await _run(go())


# ---------------------------------------------------------------- entry
def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "login":
        s = asyncio.run(auth.browser_login(headless=False))
        if not s or not s.cookies:
            sys.exit("Login did not finish.")
        s.save()
        who = asyncio.run(Brightspace(session=s).whoami())
        print(f"Logged in to {auth.host()} as {who.get('FirstName')} {who.get('LastName')}.")
        return
    if args and args[0] == "whoami":
        print(asyncio.run(Brightspace().whoami()))
        return
    mcp.run()


if __name__ == "__main__":
    main()
