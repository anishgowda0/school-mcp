"""MCP server exposing Brightspace, Gradescope, myPurdue and BoilerClasses to Claude.

The last two are Purdue-only and stay off at other schools."""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import auth, remote
from .client import Brightspace, BrightspaceError, NotLoggedIn
from .gradescope import Gradescope, GradescopeError

mcp = MCPServer(
    "school",
    instructions=(
        "Coursework on Brightspace and Gradescope. Brightspace tools are unprefixed "
        "(list_courses, list_assignments, grades, ...); Gradescope tools start with "
        "gradescope_. due_soon covers both. Submissions always preview first; only submit "
        "after the user approves that exact preview."
        + (" myPurdue tools cover the degree itself: degree_audit (what's left to graduate), "
           "check_degree_plan (test future semesters against the real requirements), what_if_degree "
           "(change major / add a minor), transcript, term_grades, student_profile (holds, standing), "
           "class_schedule, exam_schedule, search_classes, class_details, course_info, textbooks, "
           "transfer_credit. They only read: they can't register, drop or save a plan. When planning, "
           "start from degree_audit and check every proposed plan with check_degree_plan. "
           "BoilerClasses tools show how past students did: course_grades (by professor), "
           "compare_courses (choose among options), find_courses (by gen-ed or GPA), professor_rating."
           if auth.is_purdue() else "")
    ),
)
logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines put student IDs in app logs
if auth.is_purdue():
    from . import boilerclasses, mypurdue_tools
    mypurdue_tools.register(mcp)
    boilerclasses.register(mcp)
_bs: Brightspace | None = None
_gs: Gradescope | None = None


def bs() -> Brightspace:
    global _bs
    if _bs is None:
        _bs = Brightspace()
    return _bs


def gs() -> Gradescope:
    global _gs
    if _gs is None:
        _gs = Gradescope()
    return _gs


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
    except (BrightspaceError, GradescopeError) as e:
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
    """Assignments (dropbox folders) in a course: id, name, due date, attachments, and
    whether you've submitted (and your score, if graded)."""
    async def go():
        folders, status = await asyncio.gather(
            bs().dropbox_folders(org_unit_id), _status_or_empty(org_unit_id))
        return [_folder_summary(f) | status.get(f.get("Id"), {}) for f in folders]
    return await _run(go())


async def _status_or_empty(ou: int) -> dict[int, dict]:
    """Submission status from the assignments page; {} if that page can't be read."""
    try:
        return await bs().dropbox_status(ou)
    except BrightspaceError:
        return {}


@mcp.tool()
async def get_assignment(org_unit_id: int, folder_id: int) -> Any:
    """One assignment's full instructions, due date, attachments, submission settings,
    and whether you've submitted (number of submissions, score if graded)."""
    async def go():
        f, status = await asyncio.gather(
            bs().dropbox_folder(org_unit_id, folder_id), _status_or_empty(org_unit_id))
        out = _folder_summary(f) | status.get(folder_id, {})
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
    """Calendar events (due dates, exams) across all courses for the next N days.
    Assignment events say whether you've already submitted (submitted: true/false)."""
    async def go():
        now = datetime.now(timezone.utc)
        fmt = "%Y-%m-%dT%H:%M:%S.000Z"
        courses = {c["org_unit_id"]: c["name"] for c in await bs().my_courses()}
        items = await bs().my_events(
            list(courses), now.strftime(fmt), (now + timedelta(days=days)).strftime(fmt)
        )
        items.sort(key=lambda e: e.get("StartDateTime") or "")

        def dropbox_id(e):
            ent = e.get("AssociatedEntity") or {}
            return ent.get("AssociatedEntityId") if ent.get("AssociatedEntityType") == "D2L.LE.Dropbox.Dropbox" else None

        ous = sorted({e.get("OrgUnitId") for e in items if dropbox_id(e)})
        statuses = dict(zip(ous, await asyncio.gather(*(_status_or_empty(ou) for ou in ous))))
        out = []
        for e in items:
            row = {"title": e.get("Title"), "course": courses.get(e.get("OrgUnitId"), e.get("OrgUnitId")),
                   "start": e.get("StartDateTime"), "end": e.get("EndDateTime"),
                   "description": _text(e.get("Description"), 500),
                   "link": (e.get("AssociatedEntity") or {}).get("Link") or e.get("CalendarEventViewUrl")}
            fid = dropbox_id(e)
            st = statuses.get(e.get("OrgUnitId"), {}).get(fid) if fid else None
            if st:
                row["submitted"] = st["submitted"]
                row["completion"] = st["completion"]
            out.append(row)
        return out
    return await _run(go())


def _downloads() -> Path:
    if auth.remote():
        return auth.files_dir()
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
        path.unlink(missing_ok=True)
        path.write_bytes(data)
        if auth.remote():
            return {"name": path.name, "bytes": len(data),
                    "note": "Saved on the server. Use read_file to read it.",
                    "user_can_download_at": os.environ.get("SCHOOL_MCP_FILES_URL")}
        return {"path": str(path), "bytes": len(data)}
    return await _run(go())


# ---------------------------------------------------------------- submit
def _find_files(file_paths: list[str]) -> tuple[list[Path], dict | None]:
    """The files to turn in, or an error. In remote mode, only from the server's files folder."""
    if not file_paths:
        return [], {"error": "No files given."}
    if auth.remote():
        found = [(p, remote.resolve(p)) for p in file_paths]
        missing = [name for name, p in found if p is None]
        return [p for _, p in found if p], remote.not_found(missing) if missing else None
    paths = [Path(p).expanduser() for p in file_paths]
    missing = [str(p) for p in paths if not p.is_file()]
    return paths, {"error": f"Files not found: {missing}"} if missing else None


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
    paths, problem = _find_files(file_paths)
    if problem:
        return problem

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


# ---------------------------------------------------------------- gradescope
def _gs_term_courses(courses: list[dict], all_terms: bool) -> list[dict]:
    if all_terms or not courses:
        return courses
    latest = courses[0]["term"]  # Gradescope lists the newest term first
    return [c for c in courses if c["term"] == latest]


@mcp.tool()
async def gradescope_courses(all_terms: bool = False) -> Any:
    """Your Gradescope courses (course_id, name, term). Only the newest term unless all_terms."""
    async def go():
        return _gs_term_courses(await gs().courses(), all_terms)
    return await _run(go())


@mcp.tool()
async def gradescope_assignments(course_id: int) -> Any:
    """Assignments in a Gradescope course: status/score, lateness, due and late-due dates."""
    return await _run(gs().assignments(course_id))


@mcp.tool()
async def gradescope_submission(course_id: int, assignment_id: int, submission_id: int | None = None) -> Any:
    """Your submission for a Gradescope assignment: total and per-question scores, grader
    comments, when it was submitted and how late."""
    return await _run(gs().submission(course_id, assignment_id, submission_id))


def _gs_method(fmt: str | None, paths: list[Path]) -> str:
    if fmt == "code":
        return "files"
    if len(paths) == 1 and paths[0].suffix.lower() == ".pdf":
        return "pdf"
    return "files"


@mcp.tool()
async def gradescope_submit(
    course_id: int,
    assignment_id: int,
    file_paths: list[str],
    confirm_token: str | None = None,
) -> Any:
    """Turn in files on Gradescope. Two steps, exactly like submit_assignment:
    first call without confirm_token returns a preview and a token (nothing is submitted);
    call again with that token only after the user approves the preview.
    A single PDF is uploaded as a PDF submission (you may still need to match pages to
    questions on the Gradescope site); anything else is uploaded as files (code assignments).
    """
    paths, problem = _find_files(file_paths)
    if problem:
        return problem

    async def go():
        assignments = await gs().assignments(course_id)
        a = next((x for x in assignments if x["assignment_id"] == assignment_id), None)
        fmt = await gs().submission_format(course_id, assignment_id) if a and a["submission_id"] else None
        method = _gs_method(fmt, paths)
        token = _confirm_token(course_id, assignment_id, f"gradescope|{method}", paths)
        if confirm_token != token:
            warnings = []
            if a is None:
                warnings.append("This assignment id wasn't found in the course's list.")
            if a and a["submission_id"]:
                warnings.append("You already have a submission; this replaces it as your active one.")
            now = datetime.now(timezone.utc).isoformat()
            if a and (a["late_due"] or a["due"]) and (a["late_due"] or a["due"]) < now:
                warnings.append("The (late) due date has passed; Gradescope will probably refuse it.")
            elif a and a["due"] and a["due"] < now:
                warnings.append("The due date has passed; this will be marked late.")
            if method == "pdf":
                warnings.append("PDF uploads may need pages matched to questions on gradescope.com afterwards.")
            if method == "files" and len(paths) == 1 and paths[0].suffix.lower() == ".pdf" and fmt == "code":
                warnings.append("This is a code assignment; the PDF will be uploaded as a plain file.")
            return {
                "submitted": False,
                "preview": {
                    "platform": "Gradescope",
                    "course_id": course_id,
                    "assignment": a["name"] if a else assignment_id,
                    "due": a and a["due"],
                    "late_due": a and a["late_due"],
                    "current_status": a and (a["score"] or a["status"]),
                    "upload_as": method,
                    "files": [{"name": p.name, "bytes": p.stat().st_size} for p in paths],
                    "warnings": warnings,
                },
                "confirm_token": token,
                "note": "Nothing was submitted. Show this preview to the user and call again "
                        "with confirm_token only if they say to submit."
                        if confirm_token is None else
                        "confirm_token did not match these files/arguments; nothing was submitted.",
            }
        result = await gs().submit(course_id, assignment_id, paths, method)
        return {"submitted": True, "assignment": a["name"] if a else assignment_id, **result,
                "check": "Open submission_url (or the assignment) on gradescope.com to confirm it arrived."}
    return await _run(go())


# ---------------------------------------------------------------- both
@mcp.tool()
async def due_soon(days: int = 7) -> Any:
    """Everything due in the next N days on Brightspace AND Gradescope, soonest first.
    Each item has submitted: true / false / null (null = not something you hand in on
    Brightspace or Gradescope, e.g. a quiz, discussion or a link elsewhere: check it yourself).
    Gradescope items you've already submitted are left out."""
    async def bs_part():
        try:
            items = await upcoming(days)
        except Exception as e:  # keep the other platform's results
            return [{"error": f"Brightspace: {e}"}]
        if isinstance(items, dict):
            return [{"error": f"Brightspace: {items.get('error')}"}]
        return [{"platform": "Brightspace", "course": e["course"], "title": e["title"],
                 "due": e["start"], "submitted": e.get("submitted"),
                 "link": e.get("link")} for e in items]

    gs_done: set[str] = set()

    async def gs_part():
        try:
            now = datetime.now(timezone.utc)
            horizon = now + timedelta(days=days)
            courses = _gs_term_courses(await gs().courses(), False)
            out = []
            for c in courses:
                for a in await gs().assignments(c["course_id"]):
                    if a["submission_id"] or a["status"] not in (None, "No Submission"):
                        gs_done.add(a["name"].strip().lower())
                        continue
                    if not a["due"]:
                        continue
                    due = datetime.fromisoformat(a["due"])
                    late_due = datetime.fromisoformat(a["late_due"]) if a["late_due"] else due
                    if now <= due <= horizon or (due < now <= late_due):
                        out.append({"platform": "Gradescope", "course": c["short_name"],
                                    "title": a["name"], "due": a["due"], "late_due": a["late_due"],
                                    "overdue": due < now, "submitted": False, "link": a["url"]})
            return out
        except (NotLoggedIn, GradescopeError) as e:
            return [{"error": f"Gradescope: {e}"}]

    b, g = await asyncio.gather(bs_part(), gs_part())
    errors = [x["error"] for x in b + g if "error" in x]
    items, seen = [], set()
    for x in b + g:
        if "error" in x:
            continue
        key = (x["platform"], x["course"], x["title"], x["due"])
        if key in seen:  # Brightspace's calendar repeats some events
            continue
        seen.add(key)
        if x["platform"] == "Brightspace" and x["title"].strip().lower() in gs_done:
            x["submitted"] = True
            x["note"] = "already submitted on Gradescope"
        items.append(x)

    def when(x):
        try:
            return datetime.fromisoformat(x["due"].replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            return datetime.max.replace(tzinfo=timezone.utc)
    items.sort(key=when)
    return {"items": items, "errors": errors or None}


# ---------------------------------------------------------------- entry
def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "setup":
        from .setup_cmd import main as setup_main
        sys.exit(setup_main(args[1:]))
    if args[:2] == ["login", "gradescope"]:
        s = asyncio.run(auth.gradescope_login(headless=False))
        if not s or not s.cookies:
            sys.exit("Login did not finish.")
        s.save()
        n = len(asyncio.run(Gradescope(session=s).courses()))
        print(f"Logged in to Gradescope ({n} courses).")
        return
    if args[:2] == ["login", "mypurdue"]:
        from .mypurdue import login_all
        print("Logged in to myPurdue: " + ", ".join(asyncio.run(login_all())) + ".")
        return
    if args and args[0] in ("send-login", "import-login"):
        from . import transfer
        sys.exit(transfer.send_main(args[1:]) if args[0] == "send-login" else transfer.import_main())
    if args and args[0] == "credentials":
        from . import signin
        sys.exit(signin.credentials_main(args[1:]))
    if args and args[0] == "login":
        s = asyncio.run(auth.browser_login(headless=False))
        if not s or not s.cookies:
            sys.exit("Login did not finish.")
        s.save()
        who = asyncio.run(Brightspace(session=s).whoami())
        print(f"Logged in to {auth.host()} as {who.get('FirstName')} {who.get('LastName')}.")
        return
    if args and args[0] == "serve":
        os.environ["SCHOOL_MCP_REMOTE"] = "1"
        remote.register(mcp)
        remote.serve(mcp, int(args[1]) if len(args) > 1 else 8102)
        return
    if args and args[0] == "whoami":
        print(asyncio.run(Brightspace().whoami()))
        return
    mcp.run()


if __name__ == "__main__":
    main()
