"""MCP tools for myPurdue: degree audit and planning, transcript, schedule and class search.
All of them only read; nothing here registers, drops, or saves anything."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from .client import NotLoggedIn
from .mypurdue import (MyPurdue, MyPurdueError, _num, _txt, audit_classes, campus_match, current_term, next_term,
                       parse_audit, parse_course, parse_meeting, parse_prereqs, parse_section,
                       parse_transcript, pick, prereq_text, prereqs_met, term_code, term_name,
                       where_applied)

_mp: MyPurdue | None = None


def mp() -> MyPurdue:
    global _mp
    if _mp is None:
        _mp = MyPurdue()
    return _mp


async def _run(coro) -> Any:
    try:
        return await coro
    except (NotLoggedIn, MyPurdueError, ValueError) as e:
        return {"error": str(e)}


# ---------------------------------------------------------------- degree
async def degree_audit(full: bool = False) -> Any:
    """Your official myPurduePlan (Degree Works) audit: percent complete, GPA, and for every
    section (degree, core curriculum, major, minor) what's still needed, with the exact courses
    that would count, and what's in progress. Start here for any degree-planning question.
    full=True also lists each finished requirement and the course that met it."""
    async def go():
        return parse_audit(await mp().audit(), full)
    return await _run(go())


async def _read_plan(semesters: dict[str, list[str]], have: dict[str, dict]
                     ) -> tuple[list[dict], list[str], list[str]]:
    """The planned courses in term order, names that don't exist, and warnings."""
    plan: list[dict] = []
    unknown: list[str] = []
    warnings: list[str] = []
    for term in sorted(semesters, key=term_code):
        code = term_code(term)
        if code < current_term():
            raise ValueError(f"{term} is already over.")
        for text in semesters[term]:
            subject, number, credits = parse_course(text)
            name = f"{subject} {number}"
            info = await mp().course(subject, number)
            if info is None:
                unknown.append(name)
                continue
            low, high = info["credits_low"], info["credits_high"]
            if credits is None:
                credits = high
                if low and low != high:
                    warnings.append(f"{name} is {low} to {high} credits; counted as {credits}. "
                                    f"Say e.g. \"{name} (3)\" to change it.")
            old = have.get(name)
            if old and old["state"] in ("passed", "in progress"):
                warnings.append(f"{name} is already {old['state']} ({term_name(old['term'] or '')}).")
            if any(p["course"] == name for p in plan):
                warnings.append(f"{name} is in the plan more than once.")
            plan.append({"term": code, "course": name, "title": info["title"], "credits": credits,
                         "subject": subject, "number": number})
    return plan, unknown, warnings


async def _prereq_problem(p: dict, catalog_term: str, taken: dict[str, str | None],
                          when: dict[str, str]) -> dict:
    """{} if a planned course's prerequisites are met by earlier terms, else what's wrong."""
    rows = parse_prereqs(await mp().course_page("getPrerequisites", catalog_term, p["subject"], p["number"]))
    ok = prereqs_met(rows, {c: g for c, g in taken.items() if when[c] < p["term"]})
    if ok is True:
        return {}
    met = "depends on a test score" if ok is None else "NO"
    if ok is False and prereqs_met(rows, {c: g for c, g in taken.items() if when[c] <= p["term"]}):
        met = "only by a class in the same term: check if that's allowed"
    return {"prerequisites": prereq_text(rows), "prerequisites_met": met}


def _year_before(code: str) -> str:
    return f"{int(code[:4]) - 1}{code[4:]}"


async def _offering(p: dict, newest: str) -> str:
    """Whether a planned course really runs in that season, judging by posted schedules."""
    subject, number, term = p["subject"], p["number"], p["term"]
    if term <= newest:  # that term's schedule is already out
        n = await mp().sections_offered(term, subject, number)
        return f"yes: {n} section{'' if n == 1 else 's'} posted" if n else "NO: not on that term's schedule"
    latest = term
    while latest > newest:
        latest = _year_before(latest)
    same = [latest, _year_before(latest)]
    for t in same:
        if await mp().sections_offered(t, subject, number):
            return f"likely: it ran in {term_name(t)}"
    if term[4:] in ("10", "20"):
        other = f"{newest[:4]}{'20' if term[4:] == '10' else '10'}"
        if other > newest:
            other = _year_before(other)
        for t in (other, _year_before(other)):
            if await mp().sections_offered(t, subject, number):
                return (f"DOUBTFUL: not in {term_name(same[0])} or {term_name(same[1])}, "
                        f"but it ran in {term_name(t)}")
        return "DOUBTFUL: no sections in any Fall or Spring of the last 2 years"
    return f"DOUBTFUL: not in {term_name(same[0])} or {term_name(same[1])}"


async def check_degree_plan(semesters: dict[str, list[str]]) -> Any:
    """Test a future course plan against your real degree requirements. Nothing is saved or
    registered, so try as many versions as you like.

    semesters: {"Fall 2027": ["ECET 43000", "STAT 30100"], "Spring 2028": ["ECET 46000", ...]}.
    Don't repeat classes already taken or registered; they're counted automatically.
    For variable-credit courses give the credits: "ECET 49900 (3)".

    Returns the new percent complete, what each course counts toward (or that it counts toward
    nothing), whether it's likely to be offered that semester (the audit itself lists courses
    Purdue no longer teaches), prerequisite and credit-load problems, and what's still missing.
    Takes a second or two per course."""
    async def go():
        now_raw = await mp().audit()
        have = {c["course"]: c for c in audit_classes(now_raw)}
        plan, unknown, warnings = await _read_plan(semesters, have)
        after_raw = await mp().plan_audit([
            {"discipline": p["subject"], "number": p["number"], "credits": str(p["credits"] or 0),
             "term": p["term"]} for p in plan])
        before, after = parse_audit(now_raw), parse_audit(after_raw)
        used = where_applied(after_raw)

        taken = {c: v["grade"] for c, v in have.items() if v["state"] != "not passed"}
        when = {c: have[c]["term"] or "" for c in taken}
        for p in plan:
            taken.setdefault(p["course"], None)
            when.setdefault(p["course"], p["term"])
        catalog_term = await _default_search_term()
        out: dict[str, list[dict]] = {}
        for p in plan:
            out.setdefault(p["term"], []).append({
                "course": p["course"], "title": p["title"], "credits": p["credits"],
                "counts_toward": used.get(p["course"]) or "no specific requirement (total credits at most)",
                "offered": await _offering(p, catalog_term),
                **await _prereq_problem(p, catalog_term, taken, when)})
        for code, rows in out.items():
            if code[4:] not in ("10", "20"):
                continue
            # Classes already registered for that term are part of its load.
            booked = sum(c["credits"] or 0 for c in have.values()
                         if c["term"] == code and c["state"] == "in progress")
            load = booked + sum(r["credits"] or 0 for r in rows)
            extra = f" ({booked} already registered)" if booked else ""
            if load > 18:
                warnings.append(f"{term_name(code)} has {load} credits{extra}; more than 18 usually needs approval.")
            elif load < 12:
                warnings.append(f"{term_name(code)} has {load} credits{extra}; under 12 isn't full-time.")
        return {
            "degree": after["degree"],
            "percent_complete": {"now": before["percent_complete"], "with_plan": after["percent_complete"]},
            "plan": {term_name(code): rows for code, rows in out.items()},
            "unknown_courses_left_out": unknown or None,
            "warnings": warnings or None,
            "still_missing": [
                {k: s[k] for k in ("section", "percent", "unmet_totals", "still_needed")}
                for s in after["sections"] if s["still_needed"] or s["unmet_totals"]],
            "note": "Unofficial what-if check; nothing was saved. Confirm with your advisor.",
        }
    return await _run(go())


async def what_if_degree(
    degree: str,
    major: str | None = None,
    minor: str | None = None,
    concentration: str | None = None,
    campus: str = "PWL",
    catalog_year: str | None = None,
    extra_courses: list[str] | None = None,
    full: bool = False,
) -> Any:
    """What if you changed major (CODO) or added a minor? Audits the classes you already have
    against another program, using myPurduePlan's What-If. Nothing about your record changes.

    Names or codes both work: degree="Computer Science-BS", minor="Economics". If something is
    ambiguous or also needed, the error lists the valid choices; call again with one.
    To test adding a minor, pass your current degree and major plus the new minor.
    catalog_year like "Fall 2026" (default: yours). campus PWL = West Lafayette, PIN = Indianapolis.
    extra_courses: future courses to pretend you've taken."""
    async def go():
        classes = []
        for text in extra_courses or []:
            subject, number, _ = parse_course(text)
            if await mp().course(subject, number) is None:
                raise ValueError(f"There's no course {subject} {number}.")
            classes.append({"discipline": subject, "number": number})
        chosen, raw = await mp().what_if({
            "catalogYear": term_code(catalog_year) if catalog_year else None, "campus": campus,
            "school": (await mp().me())["school"], "degree": degree, "major": major, "minor": minor,
            "concentration": concentration}, classes)
        now = parse_audit(await mp().audit())
        return {"what_if": chosen, "current_degree_percent": now["percent_complete"],
                **parse_audit(raw, full), "note": "What-if only; nothing was changed."}
    return await _run(go())


def _plan_courses(g: dict) -> list[dict]:
    out: list[dict] = [{"course": f"{c.get('courseDiscipline')} {c.get('courseNumber')}",
                        "credits": _num(c.get("credits"))} for c in g.get("plannedClasses") or []]
    out += [{"placeholder": _txt(c.get("placeholderValue"))} for c in g.get("plannedPlaceholders") or []]
    out += [{"one_of": _plan_courses(sub)} for sub in g.get("groups") or []]
    return out


async def saved_degree_plans(plan_id: str | None = None) -> Any:
    """Plans saved in myPurduePlan (by you or your advisor). Give plan_id for one plan's
    semester-by-semester courses."""
    async def go():
        j = await mp().plans(plan_id)
        if not plan_id:
            return {"plans": [{"plan_id": p.get("id"), "name": _txt(p.get("description")),
                               "active": p.get("isActive"), "locked": p.get("isLocked"),
                               "modified": p.get("modifyDate")} for p in j],
                    "note": None if j else "No saved plans. check_degree_plan can test ideas without one."}
        return {"name": _txt(j.get("description")), "terms": [
            {"term": (t.get("term") or {}).get("description"), "courses": _plan_courses(t.get("group") or {})}
            for t in j.get("terms") or []]}
    return await _run(go())


# ---------------------------------------------------------------- record
async def transcript() -> Any:
    """Your unofficial Purdue transcript: every term's courses, credits, grades, GPA and
    standing, transfer/AP credit, classes in progress, and totals."""
    async def go():
        return {**parse_transcript(await mp().transcript()), "note": "Unofficial transcript."}
    return await _run(go())


async def term_grades(term: str | None = None) -> Any:
    """Midterm and final grades posted by the registrar (not Brightspace's gradebook).
    term like "Fall 2026"; leave it out for every term, newest first."""
    async def go():
        rows = await mp().term_grades(term_code(term) if term else None)
        rows.sort(key=lambda r: r.get("termCode") or "", reverse=True)
        return [{"term": r.get("termDescription"), "course": f"{r.get('subjectCode')} {r.get('courseNumber')}",
                 "title": _txt(r.get("courseTitle")), "crn": r.get("courseReferenceNumber"),
                 "midterm": r.get("midtermGrade"), "final": r.get("finalGrade"),
                 "credits": _num(r.get("hoursAttempted"))} for r in rows]
    return await _run(go())


async def student_profile() -> Any:
    """Your standing at Purdue: holds, registration status and time ticket, academic standing,
    advisor, GPA and hours, degree and catalog year."""
    async def go():
        me, p = await mp().me(), await mp().profile()
        n, g = p["notices"], p["gpa"]
        status = n.get("regStudentStatus") or {}
        return {
            "degree": me["degree_name"], "catalog_year": term_name(me["catalog_year"] or ""),
            "advisor": me["facts"].get("ADVRRPT"),
            "academic_standing": (n.get("academicStanding") or {}).get("description")
            or me["facts"].get("ACSTANDING"),
            "overall_gpa": _num(g.get("overallGpa")), "overall_hours": _num(g.get("overallHours")),
            "gpa_details": [{"type": x.get("gpaTypeIndicatorDesc") or x.get("typeDesc"),
                             "level": x.get("levelDesc"), "gpa": _num(x.get("gpa")),
                             "hours": _num(x.get("hours"))} for x in g.get("gpas") or []],
            # Keep whatever Banner says about a hold (reason, office, what it blocks).
            "holds": [{k: _txt(v) if isinstance(v, str) else v for k, v in h.items()
                       if v not in (None, "", []) and k not in ("id", "class", "version")}
                      for h in p["holds"]],
            "student_status": status.get("description"), "can_register": status.get("allowsRegistration"),
            "time_tickets": n.get("timeTickets") or [], "time_ticket_required": n.get("timeTicketRequired"),
        }
    return await _run(go())


# ---------------------------------------------------------------- schedule and classes
async def class_schedule(term: str | None = None) -> Any:
    """Classes you're registered for in a term: CRN, credits, instructor, days, times, rooms.
    term like "Spring 2027"; default is the current term. Works for past terms too."""
    async def go():
        code = term_code(term) if term else current_term()
        d = await mp().registration(code)
        return {"term": term_name(code), "total_credits": _num(d.get("totalCredit")), "classes": [
            {"course": f"{r.get('subject')} {r.get('courseNumber')}", "title": _txt(r.get("courseTitle")),
             "crn": r.get("courseReferenceNumber"), "section": r.get("sequenceNumber"),
             "type": _txt(r.get("scheduleDescription")), "credits": _num(r.get("creditHour")),
             "status": _txt(r.get("courseRegistrationStatusDescription")).strip("* "),
             "instructors": [_txt(x) for x in r.get("instructorNames") or []],
             "meetings": [parse_meeting(m) for m in r.get("meetingTimes") or []]}
            for r in d.get("registrations") or []]}
    return await _run(go())


async def exam_schedule() -> Any:
    """Your final and evening midterm exams this term with date, time and room."""
    async def go():
        out = []
        for e in await mp().events():
            if "exam" not in (e["type"] or "").lower():
                continue
            try:
                day = datetime.strptime(e["date"], "%m/%d/%Y").date()
            except (TypeError, ValueError):
                day = None
            out.append((day or date.max, {
                **{k: e[k] for k in ("course", "title", "type", "start", "end", "where")},
                "date": day.strftime("%a %Y-%m-%d") if day else e["date"],
                "over": bool(day and day < date.today())}))
        out.sort(key=lambda x: x[0])
        return {"exams": [x for _, x in out],
                "note": None if out else "No exams are posted for you yet."}
    return await _run(go())


async def _default_search_term() -> str:
    """The newest Fall/Spring whose classes can still be registered for."""
    for t in await mp().terms():
        if t["code"][4:] in ("10", "20") and "view only" not in t["description"].lower():
            return t["code"]
    return next_term(current_term())


async def search_classes(
    course: str | None = None,
    subject: str | None = None,
    keyword: str | None = None,
    term: str | None = None,
    open_only: bool = False,
    campus: str | None = "West Lafayette",
    page: int = 1,
) -> Any:
    """Search Purdue's schedule of classes: sections with CRN, open seats, instructor, days,
    times and rooms. Give a course ("ECET 33900"), a subject ("ECET"), and/or a keyword.
    term like "Spring 2027" (default: the newest term open for registration).
    campus matches part of the campus name; None for all. 50 sections per page."""
    async def go():
        if not (course or subject or keyword):
            raise ValueError("Give a course, a subject or a keyword.")
        code = term_code(term) if term else await _default_search_term()
        f: dict[str, str] = {}
        if course:
            f["txt_subject"], f["txt_courseNumber"], _ = parse_course(course)
        elif subject:
            f["txt_subject"] = subject.strip().upper()
        if keyword:
            f["txt_keywordlike"] = keyword
        if open_only:
            f["chk_open_only"] = "true"
        j = await mp().search(code, (max(page, 1) - 1) * 50, 50, **f)
        rows = [parse_section(s) for s in j.get("data") or []]
        here = [r for r in rows if not campus or campus_match(campus, r["campus"])]
        total = j.get("totalCount") or 0
        return {"term": term_name(code), "sections_found": total, "page": page,
                "pages": -(-total // 50), "sections": here,
                "hidden_other_campuses": len(rows) - len(here) or None,
                "note": None if total else "No sections: it may not be offered that term."}
    return await _run(go())


def _coreqs(page: str) -> str:
    t = re.sub(r"^Corequisites\s*", "", _txt(page))
    return "none listed" if t.startswith("No corequisite") else t


async def class_details(crn: str, term: str | None = None) -> Any:
    """One section (by CRN): seats, description, prerequisites, corequisites and restrictions."""
    async def go():
        code = term_code(term) if term else await _default_search_term()
        out: dict[str, Any] = {"crn": crn, "term": term_name(code)}
        for key, what in (("details", "getClassDetails"), ("seats", "getEnrollmentInfo"),
                          ("description", "getCourseDescription"), ("corequisites", "getCorequisites"),
                          ("restrictions", "getRestrictions")):
            page = await mp().section_page(what, code, crn)
            out[key] = _coreqs(page) if key == "corequisites" else _txt(page)
        rows = parse_prereqs(await mp().section_page("getSectionPrerequisites", code, crn))
        out["prerequisites"] = prereq_text(rows) or "none listed"
        return out
    return await _run(go())


async def course_info(course: str) -> Any:
    """A course's catalog entry: credits, description, prerequisites (and whether you meet them),
    plus which recent Fall/Spring terms it was offered, to judge when it'll run again."""
    async def go():
        subject, number, _ = parse_course(course)
        info = await mp().course(subject, number)
        if info is None:
            raise ValueError(f"There's no course {subject} {number}.")
        newest = code = await _default_search_term()
        offered = {}
        for _i in range(4):  # the newest term and the three Fall/Springs before it
            n = await mp().sections_offered(code, subject, number)
            offered[term_name(code)] = f"{n} section{'' if n == 1 else 's'} at West Lafayette" if n else "not offered"
            code = f"{code[:4]}10" if code.endswith("20") else f"{int(code[:4]) - 1}20"
        rows = parse_prereqs(await mp().course_page("getPrerequisites", newest, subject, number))
        met = prereqs_met(rows, {c["course"]: c["grade"] for c in audit_classes(await mp().audit())
                                 if c["state"] != "not passed"})
        low, high = info["credits_low"], info["credits_high"]
        return {
            "course": info["course"], "title": info["title"],
            "credits": high if low in (0, None, high) else f"{low} to {high}",
            "description": _txt(await mp().course_page("getCourseDescription", newest, subject, number)),
            "prerequisites": prereq_text(rows) or "none listed",
            "you_meet_prerequisites": "depends on a test score" if met is None else met,
            "corequisites": _coreqs(await mp().course_page("getCorequisites", newest, subject, number)),
            "recently_offered": offered,
        }
    return await _run(go())


# ---------------------------------------------------------------- extras
async def textbooks(term: str | None = None) -> Any:
    """Required and optional textbooks for the classes you're registered in."""
    async def go():
        return await mp().textbooks(term_code(term) if term else current_term())
    return await _run(go())


def _equivalents(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        gives = f"{r.get('purdueSubject')} {r.get('purdueCourse')} ({r.get('purdueCredits')} cr)"
        if not (r.get("transferSchool") or "").strip() and out:
            out[-1]["counts_as"] += f" + {gives}"  # the same course also gives extra credit
            continue
        out.append({"school": r.get("transferSchool"),
                    "course": f"{r.get('transferSubject')} {r.get('transferCourse')}",
                    "title": r.get("transferTitle"), "credits": r.get("transferCredits"),
                    "counts_as": gives})
    return out


async def transfer_credit(course: str, state: str = "IN", school: str | None = None) -> Any:
    """Which courses at other colleges transfer to Purdue as a given course (e.g. to take a
    requirement at a community college over the summer). state: "IN", or a country outside the US;
    school narrows it to one college."""
    async def go():
        subject, number, _ = parse_course(course)
        base = {"subject": subject, "course": number}

        async def places(location: str) -> list[dict]:
            return await mp().transfer_lookup("getPurdueStateCountries", selectedOption=location,
                                              previousOption="", location=location, **base)
        location = "US"
        options = await places(location)
        try:
            place = pick(options, state, "state", "code", "desc")
        except ValueError:
            location = "Outside US"
            place = pick(await places(location), state, "state or country", "code", "desc")
        schools = await mp().transfer_lookup("getPurdueSchools", selectedOption=place["code"],
                                             previousOption=location, location=location, **base)
        if not schools:
            return {"course": f"{subject} {number}", "equivalents": [], "note": f"None in {place['desc']}."}
        which = pick(schools, school, "school", "code", "desc")["code"] if school else next(
            (s["code"] for s in schools if s["desc"] == "All Schools"), schools[0]["code"])
        j = await mp().transfer_lookup("getResults", opt1=subject, opt2=number, opt3=location,
                                       opt4=place["code"], opt5=which)
        return {
            "course": f"{subject} {number}", "place": place["desc"],
            "equivalents": _equivalents(j.get("results") or []),
            "only_as_a_group": j.get("resultsGroup") or None,
            "note": "A guide, not a promise: check with your advisor before enrolling elsewhere.",
        }
    return await _run(go())


TOOLS = (degree_audit, check_degree_plan, what_if_degree, saved_degree_plans, transcript, term_grades,
         student_profile, class_schedule, exam_schedule, search_classes, class_details, course_info,
         textbooks, transfer_credit)


def register(mcp) -> None:
    for fn in TOOLS:
        mcp.tool()(fn)
