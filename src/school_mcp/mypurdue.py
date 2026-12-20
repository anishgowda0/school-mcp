"""myPurdue client: Degree Works (myPurduePlan), Banner self-service and the smaller
student apps. None has a student API key, so this makes the same requests their own
pages make, using your browser login's cookies."""
from __future__ import annotations

import asyncio
import csv
import html
import io
import re
from datetime import date, datetime
from typing import Any

import httpx
from bs4 import BeautifulSoup

from . import auth, signin
from .client import NotLoggedIn

RETRY_DELAY = 1.5


class MyPurdueError(Exception):
    def __init__(self, status: int, path: str, detail: str = ""):
        super().__init__(f"myPurdue returned {status} for {path}{': ' + detail if detail else ''}")
        self.status = status


class App:
    """One signed-in myPurdue app; signs in again by itself when its session ends."""

    def __init__(self, name: str, session: auth.Session | None = None, refresher=None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.name = name
        self.base = auth.MYPURDUE_APPS[name][0]
        self.session = session if session is not None else auth.Session.load(f"mypurdue_{name}")
        self._refresher = refresher or (lambda headless: auth.mypurdue_login(name, headless))
        self._http = httpx.AsyncClient(transport=transport, timeout=30, follow_redirects=False)
        self._lock = asyncio.Lock()
        self._one_at_a_time = asyncio.Lock()

    async def _refresh(self, stale: auth.Session | None) -> None:
        async with self._lock:
            if self.session is not stale:  # another call already signed in again
                return
            s = await self._quiet_login()
            if not s or not s.cookies:
                try:
                    s = await self._refresher(False)
                except Exception:  # noqa: BLE001 - the window was closed or timed out
                    s = None
            if s and s.cookies:
                self.session = s
                s.save()
                return
        raise NotLoggedIn("Not logged in to myPurdue. Run `school-mcp login mypurdue` and finish "
                          "the Purdue sign-in in the window that opens.")

    async def _quiet_login(self) -> auth.Session | None:
        """Sign in without a window; None if Purdue wants the user to type something."""
        for attempt in (0, 1):
            try:
                return await self._refresher(True)
            except signin.LoginPrompt:
                raise  # tell the user what to approve; don't call it a page problem
            except Exception as e:  # noqa: BLE001 - Playwright raises a generic Error
                if attempt:
                    reason = str(e).split("\n")[0][:200]
                    raise MyPurdueError(0, self.base, f"couldn't open the sign-in page ({reason})") from e
                await asyncio.sleep(RETRY_DELAY)
        return None

    async def _send(self, method: str, url: str, headers: dict, **kw: Any) -> httpx.Response:
        """One request at a time per app; Banner sometimes drops connections, so retry that once.
        Safe because nothing here changes data on the Purdue side."""
        async with self._one_at_a_time:
            for attempt in (0, 1):
                # The session holds the cookies; the shared client must not add its own copies.
                self._http.cookies.clear()
                try:
                    return await self._http.request(method, url, headers=headers, **kw)
                except httpx.TransportError as e:
                    if attempt:
                        raise MyPurdueError(0, url, f"connection problem ({type(e).__name__}); "
                                                    "try again shortly") from e
                await asyncio.sleep(RETRY_DELAY)
        raise AssertionError("unreachable")

    async def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/html, */*",
                   **kw.pop("headers", {})}
        if not self.session or not self.session.cookies:
            await self._refresh(self.session)
        for attempt in (0, 1):
            used = self.session
            jar = "; ".join(f"{k}={v}" for k, v in used.cookies.items())
            r = await self._send(method, self.base + path, {**headers, "Cookie": jar}, **kw)
            # Apps hand out or rotate session cookies; keep them for the next call.
            for cookie in r.cookies.jar:
                used.cookies[cookie.name] = cookie.value or ""
            loc = r.headers.get("location", "")
            to_login = r.status_code in (301, 302, 303, 307) and ("sso.purdue.edu" in loc or "/login" in loc
                                                                   or "/saml" in loc)
            if not to_login and r.status_code != 401:
                return r
            if attempt == 0:
                await self._refresh(used)
        raise NotLoggedIn(f"The myPurdue login didn't stick for {self.base}; "
                          "run `school-mcp login mypurdue`.")

    async def text(self, method: str, path: str, **kw: Any) -> str:
        r = await self.request(method, path, **kw)
        if r.status_code != 200:
            raise MyPurdueError(r.status_code, path)
        return r.text

    async def json(self, method: str, path: str, **kw: Any) -> Any:
        r = await self.request(method, path, **kw)
        if r.status_code != 200:
            detail = ""
            if "json" in r.headers.get("content-type", ""):
                detail = r.text[:300]
            raise MyPurdueError(r.status_code, path, detail)
        try:
            return r.json()
        except ValueError:
            raise MyPurdueError(r.status_code, path, "expected data but got a web page") from None


def _txt(x: Any) -> str:
    """Plain text from a bit of HTML (Banner escapes everything it returns)."""
    if x is None:
        return ""
    t = BeautifulSoup(str(x), "html.parser").get_text(" ") if "<" in str(x) else str(x)
    return re.sub(r"\s+", " ", html.unescape(t).replace("\xa0", " ")).strip()


def _num(x: Any) -> float | None:
    try:
        n = float(x)
    except (TypeError, ValueError):
        return None
    return int(n) if n == int(n) else n


# ------------------------------------------------------------------ terms and courses
SEASONS = {"fall": "10", "winter": "13", "spring": "20", "summer": "30"}


def term_code(term: str) -> str:
    """'Spring 2027' -> '202720'. Purdue's year runs Fall-Summer, so Fall 2026 is '202710'."""
    t = str(term).strip()
    if re.fullmatch(r"\d{4}(10|13|20|30)", t):
        return t
    m = re.fullmatch(r"(fall|winter|spring|summer)\s*'?(\d{4}|\d{2})", t, re.I)
    if not m:
        raise ValueError(f"Can't read the term {term!r}. Write it like 'Fall 2027'.")
    season, year = m.group(1).lower(), int(m.group(2))
    year += 2000 if year < 100 else 0
    return f"{year + (season in ('fall', 'winter'))}{SEASONS[season]}"


def term_name(code: str) -> str:
    season = {v: k for k, v in SEASONS.items()}.get(str(code)[4:])
    if not season:
        return str(code)
    return f"{season.title()} {int(code[:4]) - (season in ('fall', 'winter'))}"


def current_term(today: date | None = None) -> str:
    d = today or date.today()
    if d.month >= 8:
        return f"{d.year + 1}10"
    return f"{d.year}20" if d.month <= 5 else f"{d.year}30"


def next_term(code: str) -> str:
    """The next Fall or Spring after a term."""
    year = int(code[:4])
    return f"{year}20" if code[4:] in ("10", "13") else f"{year + 1}10"


def parse_course(text: str) -> tuple[str, str, float | None]:
    """'ECET 339', 'ecet33900' or 'ECET 49900 (3 cr)' -> (subject, 5-digit number, credits or None)."""
    m = re.fullmatch(r"\s*([A-Za-z]{2,5})\s*-?\s*([0-9A-Za-z]{3,5})\s*(?:[(:,]?\s*(\d+(?:\.\d+)?)\s*"
                     r"(?:cr|credits?|hrs?)?\.?\s*\)?)?\s*", str(text))
    if not m or not re.search(r"\d", m.group(2)):
        raise ValueError(f"Can't read the course {text!r}. Write it like 'ECET 33900'.")
    num = m.group(2).upper()
    return m.group(1).upper(), num + "00" if re.fullmatch(r"\d{3}", num) else num, _num(m.group(3))


# ------------------------------------------------------------------ Degree Works audits
MAX_COURSES = 40


def _course_choice(arr: list[dict], connector: str | None) -> str:
    """A requirement's course list as text: 'ECET 43000 or ECET 48000-49999'."""
    out, last = [], ""
    for c in arr or []:
        disc = c.get("discipline") or last
        last = disc
        num = c.get("number") or ""
        if c.get("numberEnd"):
            num = f"{num}-{c['numberEnd']}"
        name = ("any course" if disc == "@" and num == "@" else
                f"any {num} course" if disc == "@" else
                f"any {disc} course" if num == "@" else f"{disc} {num.replace('@', '*')}")
        for w in c.get("withArray") or []:
            name += f" with {str(w.get('code', '')).lower()} {w.get('operator', '=')} {'/'.join(w.get('valueList') or [])}"
        out.append(name)
    more = len(out) - MAX_COURSES
    return (" and " if connector == "+" else " or ").join(out[:MAX_COURSES]) + (
        f" ... (+{more} more choices)" if more > 0 else "")


def _amount(req: dict, prefix: str = "") -> str | None:
    bits = []
    for key, word in (("classes", "class"), ("credits", "credit")):
        n = _num(req.get(key) if prefix == "" else req.get(key + prefix))
        if n:
            bits.append(f"{n} {word}{'' if n == 1 else 'es' if word == 'class' else 's'}")
    joiner = " and " if str(req.get("classCreditOperator")).upper() == "AND" else " or "
    return joiner.join(bits) or None


def _applied(rule: dict) -> list[dict]:
    return (rule.get("classesAppliedToRule") or {}).get("classArray") or []


def _course_name(c: dict) -> str:
    return f"{c.get('discipline')} {c.get('number')}"


def _children(rule: dict) -> list[dict]:
    """Nested rules, following only the branch of an if/else that applies."""
    out = list(rule.get("ruleArray") or [])
    req = rule.get("requirement") or {}
    verdict = str(rule.get("booleanEvaluation") or "").lower()
    for part, skip in (("ifPart", "false"), ("elsePart", "true")):
        if verdict != skip:
            out += (req.get(part) or {}).get("ruleArray") or []
    return out


def _rule(rule: dict) -> dict | None:
    """One requirement: what it is, whether it's done, and what would finish it."""
    kind, req = rule.get("ruleType"), rule.get("requirement") or {}
    if kind in ("Block", "Blocktype", "IncludeBlocksWithThisValue"):
        return None  # points at another section of the audit, which is listed on its own
    pct = _num(rule.get("percentComplete")) or 0
    out: dict[str, Any] = {
        "requirement": _txt(rule.get("label")),
        "status": "done" if pct >= 100 else "in progress" if pct >= 98 else "needed",
    }
    applied = _applied(rule)
    if applied:
        out["courses"] = [f"{_course_name(c)} ({c.get('letterGrade') or '?'})" for c in applied]
    if kind == "Course" and out["status"] == "needed":
        advice = rule.get("advice") or {}
        src = advice if advice.get("courseArray") else req
        out["still_need"] = _amount(advice) or _amount(req, "Begin")
        out["choose_from"] = _course_choice(src.get("courseArray") or [], src.get("connector"))
        exc = (req.get("except") or {}).get("courseArray")
        if exc:
            out["except"] = _course_choice(exc, ",")
    elif kind == "Noncourse" and out["status"] == "needed":
        out["still_need"] = "not a course (event, test, paperwork or milestone)"
    elif kind == "Group" and out["status"] == "needed":
        out["choose"] = _num(req.get("numberOfGroups"))
        out["options"] = [x for x in map(_rule, _children(rule)) if x]
    return out


def _flat_rules(rules: list[dict]) -> list[dict]:
    """Requirements in a section, with Subset/If wrappers removed."""
    out = []
    for r in rules or []:
        if r.get("ruleType") in ("Subset", "IfStmt"):
            out += _flat_rules(_children(r))
        else:
            x = _rule(r)
            if x:
                out.append(x)
    return out


def parse_audit(a: dict, full: bool = False) -> dict:
    """Degree Works audit JSON -> progress, what's left, and what's in progress."""
    if not a.get("auditHeader"):
        err = a.get("error") or {}
        raise MyPurdueError(200, "/api/audit", err.get("whatMessage") or "Degree Works returned no audit")
    h = a["auditHeader"]
    sections = []
    for b in a.get("blockArray") or []:
        rules = _flat_rules(b.get("ruleArray") or [])
        unmet = []
        for q in (b.get("header") or {}).get("qualifierArray") or []:
            if str(q.get("satisfied")).lower() == "no":
                what = _txt(q.get("label") or q.get("text"))
                need = f" ({q['needed']} more needed)" if q.get("needed") else ""
                unmet.append(f"{what}: {q.get('applied') or 0} so far{need}")
        sec: dict[str, Any] = {
            "section": _txt(b.get("title")),
            "percent": round(_num(b.get("percentComplete")) or 0),
            "credits_applied": _num(b.get("creditsApplied")),
            "gpa": _num(b.get("gpa")),
            "catalog_year": b.get("catalogYearLit"),
            "unmet_totals": unmet or None,
            "still_needed": [r for r in rules if r["status"] == "needed"],
            "in_progress": [r for r in rules if r["status"] == "in progress"],
        }
        done = [r for r in rules if r["status"] == "done"]
        sec["done"] = done if full else len(done)
        sections.append(sec)
    deg = next(iter((a.get("degreeInformation") or {}).get("degreeDataArray") or []), {})
    def listed(key):
        return [f"{_course_name(c)} ({c.get('letterGrade')})" for c in (a.get(key) or {}).get("classArray") or []]
    return {
        "degree": deg.get("degreeLiteral"),
        "goals": [f"{g.get('code', '').title()}: {g.get('valueLiteral')}"
                  for g in (a.get("degreeInformation") or {}).get("goalArray") or []
                  if g.get("valueLiteral")],
        "percent_complete": _num(h.get("percentComplete")),
        "gpa": _num(h.get("studentSystemGpa")),
        "audit_date": "-".join(filter(None, (h.get("dateYear"), h.get("dateMonth"), h.get("dateDay")))),
        "sections": sections,
        "not_counting_toward_a_requirement": listed("fallThrough"),
        "not_enough_grade_or_withdrawn": listed("insufficient"),
        "over_the_limit": listed("overTheLimit"),
    }


def audit_classes(a: dict) -> list[dict]:
    """Every class on the record: completed, in progress, registered or planned."""
    out = []
    for c in (a.get("classInformation") or {}).get("classArray") or []:
        grade = c.get("letterGrade")
        out.append({
            "course": _course_name(c), "title": _txt(c.get("courseTitle")), "term": c.get("term"),
            "credits": _num(c.get("credits")), "grade": grade,
            "state": ("planned" if grade == "PLAN" else "in progress" if c.get("inProgress") == "Y"
                      else "passed" if c.get("passed") == "Y" else "not passed"),
        })
    return out


def where_applied(a: dict) -> dict[str, list[str]]:
    """Planned course -> the requirements Degree Works used it for."""
    out: dict[str, list[str]] = {}

    def walk(rules, section):
        for r in rules or []:
            for c in _applied(r):
                if c.get("letterGrade") == "PLAN":
                    out.setdefault(_course_name(c), []).append(f"{section}: {_txt(r.get('label'))}")
            walk(_children(r), section)
    for b in a.get("blockArray") or []:
        walk(b.get("ruleArray"), _txt(b.get("title")))
    return out


# ------------------------------------------------------------------ prerequisites
def parse_prereqs(page: str) -> list[dict]:
    """Rows of Banner's prerequisite table: {join, open, course|test, grade, close}."""
    rows = []
    table = BeautifulSoup(page, "html.parser").select_one("table.basePreqTable")
    for tr in table.select("tbody tr") if table else []:
        td = [_txt(x.get_text(" ")) for x in tr.find_all("td")]
        if len(td) < 9:
            continue
        subject = td[4].split("-")[0].strip()
        rows.append({
            "join": td[0].lower() or None, "open": td[1].count("("), "close": td[8].count(")"),
            "course": f"{subject} {td[5]}" if subject else None, "grade": td[7] or None,
            "test": f"{td[2]} {td[3]}".strip() or None,
        })
    return rows


def prereq_text(rows: list[dict]) -> str | None:
    bits = []
    for i, r in enumerate(rows):
        item = f"{r['course']} ({r['grade']} or better)" if r["course"] and r["grade"] not in (None, "D-") else (
            r["course"] or f"test score {r['test']}")
        bits.append((f"{r['join'] or 'and'} " if i else "") + "(" * r["open"] + item + ")" * r["close"])
    return " ".join(bits) or None


GRADES = ["F", "D-", "D", "D+", "C-", "C", "C+", "B-", "B", "B+", "A-", "A", "A+"]


def grade_ok(have: str | None, need: str | None) -> bool:
    """Anything that isn't a letter grade (transfer, pass, in progress, planned) is taken as fine."""
    if have not in GRADES or need not in GRADES:
        return have not in ("W", "WF", "N", "U", "E", "I", "F")
    return GRADES.index(have) >= GRADES.index(need)


def prereqs_met(rows: list[dict], taken: dict[str, str | None]) -> bool | None:
    """Do the courses in `taken` (course -> grade) meet these prerequisites?
    None when it hangs on a test score. 'and' binds tighter than 'or', as in Banner."""
    tokens: list[Any] = []
    for i, r in enumerate(rows):
        if i:
            tokens.append(r["join"] or "and")
        tokens += ["("] * r["open"]
        tokens.append((r["course"] in taken and grade_ok(taken[r["course"]], r["grade"]))
                      if r["course"] else None)
        tokens += [")"] * r["close"]
    pos = 0

    def atom():
        nonlocal pos
        if pos < len(tokens) and tokens[pos] == "(":
            pos += 1
            v = either()
            if pos < len(tokens) and tokens[pos] == ")":
                pos += 1
            return v
        v = tokens[pos] if pos < len(tokens) else None
        pos += 1
        return v if isinstance(v, bool) else None

    def both():
        nonlocal pos
        v = atom()
        while pos < len(tokens) and tokens[pos] == "and":
            pos += 1
            w = atom()
            v = False if v is False or w is False else None if v is None or w is None else True
        return v

    def either():
        nonlocal pos
        v = both()
        while pos < len(tokens) and tokens[pos] == "or":
            pos += 1
            w = both()
            v = True if v is True or w is True else None if v is None or w is None else False
        return v
    return either() if rows else True


# ------------------------------------------------------------------ Banner pages
def _clock(t: str | None) -> str | None:
    if not t or not re.fullmatch(r"\d{4}", t):
        return None
    h, m = int(t[:2]), t[2:]
    return f"{(h - 1) % 12 + 1}:{m} {'AM' if h < 12 else 'PM'}"


DAYS = (("monday", "Mon"), ("tuesday", "Tue"), ("wednesday", "Wed"), ("thursday", "Thu"),
        ("friday", "Fri"), ("saturday", "Sat"), ("sunday", "Sun"))


def parse_meeting(m: dict) -> dict:
    m = m.get("meetingTime") or m
    start, end = _clock(m.get("beginTime")), _clock(m.get("endTime"))
    return {
        "days": " ".join(short for key, short in DAYS if m.get(key)) or None,
        "time": f"{start}-{end}" if start and end else None,
        "where": " ".join(filter(None, (_txt(m.get("buildingDescription")), _txt(m.get("room"))))) or None,
        "dates": f"{m.get('startDate')} to {m.get('endDate')}" if m.get("startDate") else None,
        "type": _txt(m.get("meetingTypeDescription")) or None,
    }


def campus_match(wanted: str, have: str | None) -> bool:
    """Purdue abbreviates ('Indianapolis and W Lafayette')."""
    h = (have or "").lower().replace("w lafayette", "west lafayette")
    return not h or wanted.strip().lower() in h


def parse_section(s: dict) -> dict:
    low, high = _num(s.get("creditHourLow")), _num(s.get("creditHourHigh"))
    return {
        "course": f"{s.get('subject')} {s.get('courseNumber')}",
        "title": _txt(s.get("courseTitle")),
        "crn": s.get("courseReferenceNumber"),
        "section": s.get("sequenceNumber"),
        "type": s.get("scheduleTypeDescription"),
        "campus": s.get("campusDescription"),
        "credits": _num(s.get("creditHours")) if s.get("creditHours") is not None
        else f"{low} to {high}" if high else low,
        "open": s.get("openSection"),
        "seats_left": s.get("seatsAvailable"),
        "capacity": s.get("maximumEnrollment"),
        "waitlisted": s.get("waitCount"),
        "instructors": [_txt(f.get("displayName")) for f in s.get("faculty") or []],
        "meetings": [parse_meeting(m) for m in s.get("meetingsFaculty") or []],
        "linked_sections_required": bool(s.get("isSectionLinked")),
    }


def parse_transcript(j: dict) -> dict:
    """Banner's academic transcript -> terms with courses, GPA and standing, plus totals."""
    if j.get("hasError"):
        raise MyPurdueError(200, "/ssb/academicTranscript", "; ".join(map(str, j.get("errorList") or [])))

    def totals(t: dict) -> dict:
        return {"label": _txt(t.get("firstColumn")).rstrip(":"),
                "attempted": _num(t.get("attemptHours") or t.get("attemptedHours")),
                "earned": _num(t.get("earnedHours")), "gpa_hours": _num(t.get("gpaHours")),
                "quality_points": _num(t.get("qualityPoints")), "gpa": _num(t.get("gpa"))}

    def terms(key: str, inner: str) -> list[dict]:
        out = []
        for t in j.get(key) or []:
            for credit in t.get(inner) or []:
                info = next(iter(credit.get("infoMap") or []), {})
                courses = []
                for c in credit.get("subjectGrid") or []:
                    title = c.get("title")
                    courses.append({
                        "course": f"{c.get('subjectCode')} {c.get('courseNumber')}",
                        "title": _txt(title[0] if isinstance(title, list) and title else title),
                        "credits": _num(c.get("creditHours")), "grade": c.get("grade"),
                        "repeat": c.get("r") or None})
                row = {"term": _txt(info.get("period")) or term_name(str(t.get("termCode"))),
                       "major": _txt(info.get("major")) or None,
                       "standing": _txt(info.get("academicStand")) or None, "courses": courses}
                sums = [x for group in credit.get("periodTotal") or [] for x in group]
                if sums:
                    row["totals"] = [totals(x) for x in sums]
                out.append(row)
        return out

    transfer = []
    for t in (j.get("viewtransferCreditData") or {}).get("transferCreditList") or []:
        transfer.append({"from": _txt(t.get("collegeName")), "courses": [
            {"course": f"{c.get('subject')} {c.get('course')}", "title": _txt(c.get("title")),
             "credits": _num(c.get("creditHours")), "grade": c.get("grade")}
            for c in t.get("transferCreditInfo") or []]})
    info = j.get("studentInformation") or {}
    cur = next(iter(info.get("curriculumInfo") or []), {})
    return {
        "name": _txt(next(iter(info.get("studentInfo") or []), {}).get("studentName")),
        "program": _txt(cur.get("program")) or None,
        "college": _txt(cur.get("college")) or None,
        "major": [_txt(x) for x in cur.get("major") or []],
        "minor": [_txt(x) for x in cur.get("minor") or []],
        "degrees_awarded": len((j.get("degreeGranted") or {}).get("degreeGrantedInfo") or []),
        "transfer_credit": transfer,
        "terms": terms("institutionCredit", "creditList"),
        "in_progress": terms("courseInProgress", "courseInProgressList"),
        "totals": [totals(x) for lv in j.get("totalTranscript") or []
                   for x in lv.get("transcriptTotalsGrid") or []],
    }


def parse_events(text: str) -> list[dict]:
    """UniTime's personal schedule export (classes and exams, with rooms)."""
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        out.append({
            "course": r.get("Name"), "section": r.get("Section"), "type": r.get("Type"),
            "title": (r.get("Title") or "").strip(), "days": r.get("Day Of Week"),
            "date": r.get("First Date"), "last_date": r.get("Last Date") or None,
            "start": r.get("Published Start"), "end": r.get("Published End"),
            "where": r.get("Location"), "instructor": r.get("Instructor / Organization"),
        })
    return out


def parse_textbooks(page: str) -> dict:
    s = BeautifulSoup(page, "html.parser")
    classes = []
    for h3 in s.select("h3.mytxtbks-class-title"):
        box = h3.find_next_sibling("div")
        books = []
        for li in box.select("li") if box else []:
            facts = {_txt(dt.get_text()).lower(): _txt(dt.find_next_sibling("dd").get_text())
                     for dt in li.select("dt") if dt.find_next_sibling("dd")}
            facts.pop("link", None)
            books.append({"title": _txt(li.h4.get_text()) if li.h4 else None, **facts})
        classes.append({"class": _txt(h3.get_text(" ")), "books": books,
                        "note": None if books else _txt(box.get_text(" ")) if box else None})
    return {"heading": _txt(s.h2.get_text()) if s.h2 else None, "classes": classes}


def pick(choices: list[dict], wanted: str, what: str, key: str = "key", label: str = "description") -> dict:
    """The choice matching a code or a name; a clear error listing near matches if unsure."""
    w = wanted.strip().lower()
    def name(c):
        return _txt(c.get(label)).strip(". ").lower()
    exact = [c for c in choices if str(c.get(key)).lower() == w or name(c) == w]
    if exact:
        return exact[0]
    words = re.findall(r"\w+", w)
    near = [c for c in choices if all(x in f"{str(c.get(key)).lower()} {name(c)}" for x in words)]
    if len(near) == 1:
        return near[0]
    shown = ", ".join(f"{_txt(c.get(label))} [{c.get(key)}]" for c in (near or choices)[:40])
    raise ValueError(f"{'Several match' if near else 'No match for'} {what} {wanted!r}. "
                     f"Choose one of: {shown}" + (" ..." if len(near or choices) > 40 else ""))


# ------------------------------------------------------------------ client
JSON_HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}
AUDIT_HEADERS = {"Accept": "application/vnd.net.hedtech.degreeworks.dashboard.audit.v1+json, application/json"}


class MyPurdue:
    def __init__(self, apps: dict[str, App] | None = None):
        self._apps = apps or {}
        self._me: dict | None = None
        self._search_lock = asyncio.Lock()
        self._searching: tuple | None = None  # (session, term) Banner currently has selected
        self._offered: dict[tuple[str, str], int] = {}

    def app(self, name: str) -> App:
        if name not in self._apps:
            self._apps[name] = App(name)
        return self._apps[name]

    # ---- Degree Works --------------------------------------------------
    async def me(self) -> dict:
        """Student id, level and degree codes as Degree Works knows them."""
        if self._me is None:
            j = await self.app("plan").json("GET", "/api/students/myself")
            st = next(iter((j.get("_embedded") or {}).get("students") or []), None)
            if not st or not st.get("goals"):
                raise MyPurdueError(200, "/api/students/myself", "no degree found for this account")
            g = st["goals"][0]
            self._me = {
                "id": st["id"], "active_term": st.get("activeTerm"),
                "school": g["school"]["key"], "degree": g["degree"]["key"],
                "degree_name": g["degree"].get("description"),
                "catalog_year": (g.get("catalogYear") or {}).get("key"),
                "facts": {c["code"]: c["value"] for c in st.get("custom") or [] if c.get("code")},
            }
        return self._me

    async def audit(self) -> dict:
        me = await self.me()
        return await self.app("plan").json("GET", "/api/audit", headers=AUDIT_HEADERS, params={
            "studentId": me["id"], "school": me["school"], "degree": me["degree"],
            "is-process-new": "false", "audit-type": "AA",
            "include-inprogress": "true", "include-preregistered": "true"})

    async def plan_audit(self, classes: list[dict]) -> dict:
        """Audit as if these classes were taken too. Nothing is saved."""
        me = await self.me()
        return await self.app("plan").json("POST", "/api/audit/planner", headers=JSON_HEADERS, json={
            "studentId": me["id"], "activeTerm": me["active_term"], "school": me["school"],
            "degree": me["degree"], "planDescription": "", "classes": classes,
            "placeholders": [], "noncourses": [], "goals": []})

    async def course(self, subject: str, number: str) -> dict | None:
        """Title and credits from Degree Works' course list; None if there's no such course."""
        j = await self.app("plan").json("GET", "/api/course-link",
                                        params={"discipline": subject, "number": number})
        for c in (j.get("courseInformation") or {}).get("courses") or []:
            if c.get("subjectCode") == subject and c.get("courseNumber") == number:
                low, high = _num(c.get("creditHourLow")), _num(c.get("creditHourHigh"))
                return {"course": f"{subject} {number}", "title": _txt(c.get("title")),
                        "credits_low": low, "credits_high": high or low}
        return None

    async def plans(self, plan_id: str | None = None) -> Any:
        """Plans saved in myPurduePlan."""
        me = await self.me()
        h = {"Accept": "application/vnd.hedtech.degreeworks.plan.v3.hal+json"}
        if plan_id:
            return await self.app("plan").json("GET", f"/api/plans/{plan_id}", headers=h)
        j = await self.app("plan").json("GET", "/api/plans", headers=h, params={"studentId": me["id"]})
        return next(iter((j.get("_embedded") or {}).values()), []) if isinstance(j, dict) else j

    async def what_if(self, wanted: dict[str, str | None], classes: list[dict]) -> tuple[dict, dict]:
        """Audit the record against another program. Returns (the program chosen, audit JSON).
        Each answer narrows the next list, so fields are filled in the site's own order."""
        app, me = self.app("plan"), await self.me()
        goals = await app.json("POST", "/api/goals", json=[], headers=JSON_HEADERS)

        def field(name: str) -> dict:
            return next((g for c in goals for g in c["goals"] if g["name"] == name), {})

        chosen: dict[str, str] = {}
        for name in ("catalogYear", "campus", "school", "degree", "college", "major",
                     "concentration", "minor"):
            f, want = field(name), wanted.get(name)
            choices = f.get("choices") or []
            if name == "catalogYear":
                value = label = want or me["catalog_year"]
            elif not choices:
                if want:
                    raise ValueError(f"No {name} can be chosen for that program.")
                continue
            elif want:
                c = pick(choices, want, name)
                value, label = c["key"], _txt(c.get("description"))
            elif len(choices) == 1 and f.get("isRequired"):
                value, label = choices[0]["key"], _txt(choices[0].get("description"))
            elif f.get("isRequired"):
                shown = ", ".join(f"{_txt(c.get('description'))} [{c['key']}]" for c in choices[:60])
                raise ValueError(f"Pick a {name} too. Choices: {shown}")
            else:
                continue
            f["selectedChoices"] = [value]
            chosen[name] = label
            goals = await app.json("POST", "/api/goals", json=goals, headers=JSON_HEADERS)

        def sel(name: str) -> str | None:
            got = field(name).get("selectedChoices") or []
            return (got[0] if isinstance(got[0], str) else got[0].get("choice")) if got else None

        cat = sel("catalogYear") or me["catalog_year"]
        codes = (("major", "MAJOR"), ("minor", "MINOR"), ("concentration", "CONC"), ("college", "COLLEGE"))
        audit = await app.json("POST", "/api/audit", headers=JSON_HEADERS, json={
            "studentId": me["id"], "isIncludeInprogress": True, "isIncludePreregistered": True,
            "isKeepCurriculum": False, "school": sel("school") or me["school"], "degree": sel("degree"),
            "catalogYear": cat, "classes": classes,
            "goals": [{"code": code, "value": sel(n), "catalogYear": ""} for n, code in codes if sel(n)]})
        chosen["catalogYear"] = term_name(cat)
        return chosen, audit

    # ---- Banner: student record ---------------------------------------
    async def transcript(self) -> dict:
        app = self.app("student")
        for attempt in (0, 1):
            # The data call only works in a session that has opened the transcript page.
            await app.text("GET", "/ssb/academicTranscript")
            try:
                return await app.json("GET", "/ssb/academicTranscript/academicTranscriptPageData",
                                      params={"level": "", "type": "EXTL"})
            except MyPurdueError as e:
                if attempt or e.status != 403:
                    raise
        raise AssertionError("unreachable")

    async def term_grades(self, term: str | None) -> list[dict]:
        app = self.app("student")
        await app.text("GET", "/ssb/studentGrades")
        j = await app.json("GET", "/studentGrades/courses", params={
            "termCode": term or "-1", "levelCode": "-1", "filterText": "", "pageOffset": 0,
            "pageMaxSize": 500, "sortColumn": "-1", "sortDirection": "-1"})
        return j.get("data") or []

    async def profile(self) -> dict:
        app = self.app("student")
        page = await app.text("GET", "/ssb/studentProfile")
        m = re.search(r"personDisplayBannerId = '(\d+)'", page)
        if not m:
            raise MyPurdueError(200, "/ssb/studentProfile", "couldn't read the student profile page")
        q = {"studentId": m.group(1)}
        return {
            "notices": await app.json("GET", "/studentProfile/viewRegistrationNotices", params=q),
            "gpa": await app.json("GET", "/studentProfile/viewGPAHoursList", params=q),
            "holds": (await app.json("GET", "/studentHolds/showHolds", params=q)).get("holds") or [],
        }

    # ---- Banner: classes ----------------------------------------------
    async def terms(self) -> list[dict]:
        return await self.app("registration").json(
            "GET", "/ssb/classSearch/getTerms", params={"searchTerm": "", "offset": 1, "max": 12})

    async def registration(self, term: str) -> dict:
        """Classes you're registered for in a term, with meeting times. (Banner calls this
        route "reset"; it only switches which term the page shows.)"""
        j = await self.app("registration").json(
            "GET", "/ssb/registrationHistory/reset", params={"term": term})
        return j.get("data") or {}

    async def search(self, term: str, offset: int = 0, size: int = 50, **filters: str) -> dict:
        """Schedule of classes. Banner remembers the chosen term and the last search in the
        session, so searches run one at a time and start by clearing the previous one."""
        app = self.app("registration")
        async with self._search_lock:
            for _ in (0, 1):
                session = app.session
                if self._searching != (session, term):
                    await app.text("POST", "/ssb/term/search", params={"mode": "search"}, data={
                        "term": term, "studyPath": "", "studyPathText": "", "startDatepicker": "",
                        "endDatepicker": ""})
                    session = app.session
                await app.text("POST", "/ssb/classSearch/resetDataForm")
                j = await app.json("GET", "/ssb/searchResults/searchResults", params={
                    **filters, "txt_term": term, "startDatepicker": "", "endDatepicker": "",
                    "pageOffset": offset, "pageMaxSize": size,
                    "sortColumn": "subjectDescription", "sortDirection": "asc"})
                ok = j.get("success") is not False and app.session is session
                self._searching = (session, term) if ok else None
                if ok:
                    return j
            raise MyPurdueError(200, "/ssb/searchResults", "class search didn't respond properly; try again")

    async def sections_offered(self, term: str, subject: str, number: str) -> int:
        """How many West Lafayette sections a course has in a term."""
        key = (term, f"{subject} {number}")
        if key not in self._offered:
            j = await self.search(term, 0, 500, txt_subject=subject, txt_courseNumber=number)
            self._offered[key] = sum(campus_match("West Lafayette", s.get("campusDescription"))
                                     for s in j.get("data") or [])
        return self._offered[key]

    async def section_page(self, what: str, term: str, crn: str) -> str:
        return await self.app("registration").text(
            "POST", f"/ssb/searchResults/{what}", data={"term": term, "courseReferenceNumber": crn})

    async def course_page(self, what: str, term: str, subject: str, number: str) -> str:
        return await self.app("registration").text(
            "POST", f"/ssb/courseSearchResults/{what}",
            data={"term": term, "subjectCode": subject, "courseNumber": number})

    # ---- smaller apps --------------------------------------------------
    async def events(self) -> list[dict]:
        return parse_events(await self.app("timetable").text(
            "GET", "/export", params={"output": "events.csv", "type": "person"}))

    async def textbooks(self, term: str) -> dict:
        return parse_textbooks(await self.app("textbooks").text("GET", "/myTextbooks", params={"term": term}))

    async def transfer_lookup(self, step: str, **params: str) -> Any:
        return await self.app("transfer").json(
            "GET", f"/TransferCreditCourseGuide/{step}", params={"reportNeeded": "purdueCourse", **params})


async def login_all() -> list[str]:
    """Sign in to every myPurdue app; after the first, the others usually need no typing."""
    done = []
    for name in auth.MYPURDUE_APPS:
        s = await auth.mypurdue_login(name, True) or await auth.mypurdue_login(name, False)
        if s and s.cookies:
            s.save()
            done.append(name)
    return done
