import json
from datetime import date

import httpx
import pytest

from brightspace_mcp import auth, mypurdue as m, mypurdue_tools as t


@pytest.fixture(autouse=True)
def _tmp_state(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIGHTSPACE_MCP_HOME", str(tmp_path))
    monkeypatch.setattr(m, "RETRY_DELAY", 0)


# ------------------------------------------------------------ terms and courses
def test_term_codes():
    assert m.term_code("Fall 2026") == "202710"
    assert m.term_code("spring 27") == "202720"
    assert m.term_code("Summer 2027") == "202730"
    assert m.term_code("Winter 2026") == "202713"
    assert m.term_code("202720") == "202720"
    for code in ("202710", "202713", "202720", "202730"):
        assert m.term_code(m.term_name(code)) == code
    with pytest.raises(ValueError):
        m.term_code("next fall")


def test_current_and_next_term():
    assert m.current_term(date(2026, 12, 12)) == "202710"
    assert m.current_term(date(2027, 1, 10)) == "202720"
    assert m.current_term(date(2027, 6, 1)) == "202730"
    assert m.next_term("202710") == "202720"
    assert m.next_term("202720") == m.next_term("202730") == "202810"


def test_parse_course():
    assert m.parse_course("ecet 339") == ("ECET", "33900", None)
    assert m.parse_course("STAT30100") == ("STAT", "30100", None)
    assert m.parse_course("ECET 49900 (3)") == ("ECET", "49900", 3)
    assert m.parse_course("ECET 49900 (1.5 credits)") == ("ECET", "49900", 1.5)
    assert m.parse_course("AAAD A1410") == ("AAAD", "A1410", None)
    for bad in ("robots", "ECET", "339", ""):
        with pytest.raises(ValueError):
            m.parse_course(bad)


# ------------------------------------------------------------ audits
def _course_rule(label, pct, courses=(), choose=(), applied=(), **advice):
    r = {"label": label, "percentComplete": str(pct), "ruleType": "Course",
         "requirement": {"classesBegin": "1", "connector": ",",
                         "courseArray": [{"discipline": d, "number": n} for d, n in (courses or choose)]}}
    if choose:
        r["advice"] = {"classes": "1", "connector": ",", **advice,
                       "courseArray": [{"discipline": d, "number": n} for d, n in choose]}
    if applied:
        r["classesAppliedToRule"] = {"classArray": [
            {"discipline": d, "number": n, "letterGrade": g} for d, n, g in applied]}
    return r


def _audit(percent="76", planned=(), capstone=None):
    return {
        "auditHeader": {"percentComplete": percent, "studentSystemGpa": "3.10",
                        "dateYear": "2026", "dateMonth": "12", "dateDay": "12"},
        "degreeInformation": {"degreeDataArray": [{"degreeLiteral": "Widget Tech-BS"}],
                              "goalArray": [{"code": "MAJOR", "valueLiteral": "Widgets"}, {"code": "ADVISOR"}]},
        "blockArray": [{
            "title": "Major in Widgets", "percentComplete": "78.18", "creditsApplied": "94", "gpa": "3.0",
            "header": {"qualifierArray": [
                {"name": "CLASSESCREDITS", "label": "Credits", "satisfied": "No", "applied": "94", "needed": "23"},
                {"name": "MAXCLASS", "text": "MaxClasses 0 in "}]},
            "ruleArray": [
                {"ruleType": "Block", "label": "Core", "percentComplete": "98", "requirement": {}},
                {"ruleType": "Subset", "label": "Courses", "percentComplete": "50", "requirement": {}, "ruleArray": [
                    _course_rule("Digital", 100, [("WID", "10100")], applied=[("WID", "10100", "A")]),
                    _course_rule("Signals", 98, [("WID", "33900")], applied=[("WID", "33900", "WIP")]),
                    capstone or _course_rule("Capstone", 0, choose=[("WID", "48000"), ("WID", "48100")]),
                    {"ruleType": "Group", "label": "Pick a track", "percentComplete": "0",
                     "requirement": {"numberOfGroups": "1"}, "ruleArray": [
                         _course_rule("Track A", 0, choose=[("AAA", "@")])]}]},
                {"ruleType": "IfStmt", "label": "", "percentComplete": "0", "booleanEvaluation": "True",
                 "requirement": {"ifPart": {"ruleArray": [_course_rule("Then", 0, choose=[("@", "@")])]},
                                 "elsePart": {"ruleArray": [_course_rule("Else", 0, choose=[("B", "1")])]}}},
                {"ruleType": "Noncourse", "label": "Work hours", "percentComplete": "0", "requirement": {}}]}],
        "classInformation": {"classArray": [
            {"discipline": "WID", "number": "10100", "term": "202610", "credits": "3", "letterGrade": "A", "passed": "Y"},
            {"discipline": "MA", "number": "16100", "term": "202610", "credits": "5", "letterGrade": "F", "passed": "N"},
            {"discipline": "WID", "number": "33900", "term": "202710", "credits": "3", "letterGrade": "WIP",
             "inProgress": "Y"}, *planned]},
        "fallThrough": {"classArray": [{"discipline": "ART", "number": "10100", "letterGrade": "B"}]},
    }


def test_parse_audit():
    a = m.parse_audit(_audit())
    assert a["degree"] == "Widget Tech-BS" and a["percent_complete"] == 76 and a["gpa"] == 3.1
    assert a["goals"] == ["Major: Widgets"]
    assert a["not_counting_toward_a_requirement"] == ["ART 10100 (B)"]
    sec = a["sections"][0]
    assert sec["unmet_totals"] == ["Credits: 94 so far (23 more needed)"]
    assert sec["done"] == 1
    assert [r["requirement"] for r in sec["in_progress"]] == ["Signals"]
    needed = {r["requirement"]: r for r in sec["still_needed"]}
    assert list(needed) == ["Capstone", "Pick a track", "Then", "Work hours"]  # no Block pointer, no else-branch
    assert needed["Capstone"]["still_need"] == "1 class"
    assert needed["Capstone"]["choose_from"] == "WID 48000 or WID 48100"
    assert needed["Pick a track"]["choose"] == 1
    assert needed["Pick a track"]["options"][0]["choose_from"] == "any AAA course"
    assert needed["Then"]["choose_from"] == "any course"
    assert m.parse_audit(_audit(), full=True)["sections"][0]["done"][0]["courses"] == ["WID 10100 (A)"]


def test_parse_audit_error_is_explained():
    with pytest.raises(m.MyPurdueError, match="bad degree"):
        m.parse_audit({"error": {"whatMessage": "bad degree"}})


def test_audit_classes_and_where_applied():
    states = {c["course"]: c["state"] for c in m.audit_classes(_audit())}
    assert states == {"WID 10100": "passed", "MA 16100": "not passed", "WID 33900": "in progress"}
    done = _course_rule("Capstone", 98, [("WID", "48000")], applied=[("WID", "48000", "PLAN")])
    assert m.where_applied(_audit(capstone=done)) == {"WID 48000": ["Major in Widgets: Capstone"]}


def test_long_course_lists_are_cut():
    text = m._course_choice([{"discipline": "X", "number": str(i)} for i in range(60)], ",")
    assert "(+20 more choices)" in text
    assert m._course_choice([{"discipline": "X", "number": "100", "numberEnd": "199"}], ",") == "X 100-199"


# ------------------------------------------------------------ prerequisites
def _prereq_page(*rows):
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="basePreqTable"><tbody>{trs}</tbody></table>'


PREREQS = _prereq_page(
    ("", "", "", "", "CNIT-Comp &amp; Info Tech", "17600", "Undergraduate", "C-", ""),
    ("And", "(", "", "", "CNIT-Comp &amp; Info Tech", "24200", "Undergraduate", "C-", ""),
    ("Or", "", "", "", "ECET-Electrical", "27400", "Undergraduate", "D-", ")"))


def test_prereqs():
    rows = m.parse_prereqs(PREREQS)
    assert m.prereq_text(rows) == "CNIT 17600 (C- or better) and (CNIT 24200 (C- or better) or ECET 27400)"
    assert m.prereqs_met(rows, {"CNIT 17600": "B", "ECET 27400": "WIP"}) is True
    assert m.prereqs_met(rows, {"CNIT 17600": "D", "ECET 27400": "A"}) is False  # grade too low
    assert m.prereqs_met(rows, {"CNIT 17600": "B"}) is False
    assert m.prereqs_met(rows, {"CNIT 17600": "TR", "CNIT 24200": None}) is True  # transfer, planned
    assert m.prereqs_met([], {}) is True
    assert m.parse_prereqs("<p>No prerequisite information available.</p>") == []


def test_prereqs_with_test_scores_are_undecided():
    rows = m.parse_prereqs(_prereq_page(
        ("", "", "ALEKS", "75", "", "", "", "", ""),
        ("Or", "", "", "", "MA-Mathematics", "15300", "Undergraduate", "C-", "")))
    assert m.prereq_text(rows) == "test score ALEKS 75 or MA 15300 (C- or better)"
    assert m.prereqs_met(rows, {}) is None
    assert m.prereqs_met(rows, {"MA 15300": "B"}) is True


def test_and_binds_tighter_than_or():
    rows = m.parse_prereqs(_prereq_page(*[
        (j, "", "", "", c, "10000", "U", "D-", "") for j, c in (("", "A"), ("Or", "B"), ("And", "C"))]))
    assert m.prereqs_met(rows, {"A 10000": "A"}) is True
    assert m.prereqs_met(rows, {"B 10000": "A"}) is False


# ------------------------------------------------------------ Banner and friends
def test_parse_section_and_meeting():
    s = m.parse_section({
        "subject": "ECET", "courseNumber": "33900", "courseTitle": "Signals &amp; Systems",
        "courseReferenceNumber": "18487", "creditHours": None, "creditHourLow": 0, "creditHourHigh": 3,
        "openSection": True, "seatsAvailable": 4, "campusDescription": "Indianapolis and W Lafayette",
        "faculty": [{"displayName": "Ada Lovelace"}],
        "meetingsFaculty": [{"meetingTime": {"beginTime": "1230", "endTime": "1320", "tuesday": True,
                                             "thursday": True, "buildingDescription": "Some Hall", "room": "B058"}}]})
    assert s["title"] == "Signals & Systems" and s["credits"] == "0 to 3"
    assert s["meetings"][0]["days"] == "Tue Thu" and s["meetings"][0]["time"] == "12:30 PM-1:20 PM"
    assert m.campus_match("West Lafayette", s["campus"]) and not m.campus_match("West Lafayette", "Kokomo")
    assert m._clock("0000") == "12:00 AM" and m._clock(None) is None


def test_parse_transcript():
    out = m.parse_transcript({
        "hasError": False,
        "studentInformation": {"studentInfo": [{"studentName": "Ada L", "birthDate": "SECRET"}],
                               "curriculumInfo": [{"program": "Widget Tech-BS", "major": ["Widgets"], "minor": []}]},
        "institutionCredit": [{"termCode": "202510", "creditList": [{
            "infoMap": [{"period": "Fall 2024", "academicStand": "Good Standing"}],
            "subjectGrid": [{"subjectCode": "CS", "courseNumber": "15900", "title": ["C Programming", ""],
                             "creditHours": "3.000", "grade": "C", "r": None}],
            "periodTotal": [[{"firstColumn": "Cumulative:", "gpa": "2.00", "earnedHours": "3.000"}]]}]}],
        "courseInProgress": [{"termCode": "202710", "courseInProgressList": [{
            "infoMap": [{"period": ""}], "subjectGrid": [
                {"subjectCode": "ECET", "courseNumber": "33900", "title": "DSP", "creditHours": "3"}]}]}],
        "totalTranscript": [{"transcriptTotalsGrid": [{"firstColumn": "Overall:", "gpa": "2.00"}]}]})
    assert out["terms"][0]["courses"] == [
        {"course": "CS 15900", "title": "C Programming", "credits": 3, "grade": "C", "repeat": None}]
    assert out["terms"][0]["totals"][0] == {"label": "Cumulative", "attempted": None, "earned": 3,
                                            "gpa_hours": None, "quality_points": None, "gpa": 2}
    assert out["in_progress"][0]["term"] == "Fall 2026"
    assert out["totals"][0]["label"] == "Overall"
    assert "SECRET" not in json.dumps(out)  # birth date is left out


def test_parse_textbooks():
    page = """<h2>Textbook Materials for Fall 2026</h2>
      <h3 class="mytxtbks-class-title"><button><strong>OOP</strong> 1 - CNIT 25501</button></h3>
      <div><ul><li><h4>Java Beans</h4><dl><dt>ISBN</dt><dd>978</dd><dt>Link</dt><dd>x</dd></dl></li></ul></div>
      <h3 class="mytxtbks-class-title"><button><strong>DSP</strong> 2</button></h3><div><p>To Be Determined.</p></div>"""
    assert m.parse_textbooks(page)["classes"] == [
        {"class": "OOP 1 - CNIT 25501", "books": [{"title": "Java Beans", "isbn": "978"}], "note": None},
        {"class": "DSP 2", "books": [], "note": "To Be Determined."}]


def test_pick():
    choices = [{"key": "CS", "description": "Computer Science"}, {"key": "CSHO", "description": "Computer Science Honors"},
               {"key": "ECON", "description": "Economics"}]
    assert m.pick(choices, "cs", "major")["key"] == "CS"
    assert m.pick(choices, "Computer Science", "major")["key"] == "CS"
    assert m.pick(choices, "honors", "major")["key"] == "CSHO"
    with pytest.raises(ValueError, match="Several match.*CSHO"):
        m.pick(choices, "computer", "major")
    with pytest.raises(ValueError, match="No match.*Economics"):
        m.pick(choices, "history", "major")


# ------------------------------------------------------------ sessions
def _app(handler, sessions):
    async def refresher(headless):
        s = sessions.pop(0)
        if isinstance(s, Exception):
            raise s
        return s
    return m.App("student", auth.Session(cookies={"JSESSIONID": "old"}, site="mypurdue_student"), refresher,
                 httpx.MockTransport(handler))


async def test_signs_in_again_when_session_ends():
    def handler(req):
        if "JSESSIONID=new" in req.headers["cookie"]:
            return httpx.Response(200, json={"ok": 1}, headers={"set-cookie": "TS1=rotated; Path=/"})
        return httpx.Response(302, headers={"location": "https://sso.purdue.edu/idp/profile/cas/login"})
    app = _app(handler, [auth.Session(cookies={"JSESSIONID": "new"}, site="mypurdue_student")])
    assert await app.json("GET", "/x") == {"ok": 1}
    assert app.session.cookies == {"JSESSIONID": "new", "TS1": "rotated"}
    assert auth.Session.load("mypurdue_student").cookies["JSESSIONID"] == "new"


async def test_dropped_connection_is_retried_once():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadError("reset")
        return httpx.Response(200, json=[])
    assert await _app(handler, []).json("GET", "/x") == [] and len(calls) == 2

    def always(req):
        raise httpx.ReadError("reset")
    with pytest.raises(m.MyPurdueError, match="connection problem"):
        await _app(always, []).json("GET", "/x")


async def test_login_failures():
    def handler(req):
        return httpx.Response(401)
    # Needs typing, and the user closes the window.
    with pytest.raises(m.NotLoggedIn):
        await _app(handler, [None, RuntimeError("closed")]).json("GET", "/x")
    # Site unreachable: says so, and never opens a window.
    with pytest.raises(m.MyPurdueError, match="couldn't open the sign-in page"):
        await _app(handler, [RuntimeError("net"), RuntimeError("net")]).json("GET", "/x")


def test_only_registered_for_purdue(monkeypatch):
    monkeypatch.delenv("BRIGHTSPACE_HOST", raising=False)
    assert auth.is_purdue()
    monkeypatch.setenv("BRIGHTSPACE_HOST", "https://other.brightspace.com")
    assert not auth.is_purdue()


# ------------------------------------------------------------ planning
class FakePurdue:
    """Courses: WID 48000 runs in Fall, WID 48100 in Spring and needs 48000, WID 49000 is discontinued."""
    ran = {("202720", "WID 48100"), ("202620", "WID 48100"), ("202710", "WID 48000"), ("202710", "WID 33900")}

    def __init__(self):
        self.sent = None

    async def audit(self):
        return _audit()

    async def plan_audit(self, classes):
        self.sent = classes
        return _audit("90", capstone=_course_rule(
            "Capstone", 98, [("WID", "48000")], applied=[("WID", "48000", "PLAN")]))

    async def course(self, subject, number):
        if subject != "WID":
            return None
        low = 1 if number == "49000" else 3
        return {"course": f"{subject} {number}", "title": "T", "credits_low": low, "credits_high": 3}

    async def course_page(self, what, term, subject, number):
        return _prereq_page(("", "", "", "", "WID-Widgets", "48000", "U", "D-", "")) if number == "48100" else ""

    async def terms(self):
        return [{"code": "202730", "description": "Summer 2027 (View Only)"},
                {"code": "202720", "description": "Spring 2027"}, {"code": "202710", "description": "Fall 2026"}]

    async def sections_offered(self, term, subject, number):
        return int((term, f"{subject} {number}") in self.ran)


@pytest.fixture
def fake(monkeypatch):
    f = FakePurdue()
    monkeypatch.setattr(t, "_mp", f)
    monkeypatch.setattr(t, "current_term", lambda: "202710")
    return f


async def test_check_degree_plan(fake):
    out = await t.check_degree_plan({"Spring 2028": ["WID 481"], "Fall 2027": ["WID 480", "WID 490", "NOPE 100"]})
    assert out["percent_complete"] == {"now": 76, "with_plan": 90}
    assert list(out["plan"]) == ["Fall 2027", "Spring 2028"]
    assert out["unknown_courses_left_out"] == ["NOPE 10000"]
    fall, spring = out["plan"]["Fall 2027"], out["plan"]["Spring 2028"]
    assert fall[0]["counts_toward"] == ["Major in Widgets: Capstone"]
    assert fall[0]["offered"] == "likely: it ran in Fall 2026"
    assert fall[1]["offered"].startswith("DOUBTFUL: no sections in any")
    assert "no specific requirement" in fall[1]["counts_toward"]
    assert "prerequisites_met" not in spring[0]  # 48000 is planned the term before
    assert any("WID 49000 is 1 to 3 credits" in w for w in out["warnings"])
    assert any("Fall 2027 has 6 credits" in w for w in out["warnings"])
    assert [c["term"] for c in fake.sent] == ["202810", "202810", "202820"]


async def test_check_degree_plan_order_and_repeats(fake):
    out = await t.check_degree_plan({"Fall 2027": ["WID 48100", "WID 48000", "WID 33900"]})
    row = out["plan"]["Fall 2027"][0]
    assert row["prerequisites"] == "WID 48000"
    assert row["prerequisites_met"].startswith("only by a class in the same term")
    assert row["offered"] == "DOUBTFUL: not in Fall 2026 or Fall 2025, but it ran in Spring 2027"
    assert any("WID 33900 is already in progress (Fall 2026)" in w for w in out["warnings"])
    out = await t.check_degree_plan({"Fall 2027": ["WID 48100"]})
    assert out["plan"]["Fall 2027"][0]["prerequisites_met"] == "NO"


async def test_check_degree_plan_bad_input(fake):
    assert "already over" in (await t.check_degree_plan({"Fall 2020": ["WID 480"]}))["error"]
    assert "Can't read the term" in (await t.check_degree_plan({"someday": []}))["error"]
    assert "Can't read the course" in (await t.check_degree_plan({"Fall 2027": ["fun class"]}))["error"]


async def test_what_if_fills_fields_in_order():
    """The site only offers majors once a degree is picked, and so on."""
    order = [("catalogYear", []), ("campus", ["PWL", "PIN"]), ("school", ["UG"]), ("degree", ["CS-BS", "ART-BA"]),
             ("college", ["S"]), ("major", ["CS", "AI"]), ("concentration", ["SYS"]), ("minor", ["ECON"])]
    audits = []

    def handler(req):
        path = req.url.path
        if path.endswith("/students/myself"):
            return httpx.Response(200, json={"_embedded": {"students": [{"id": "1", "goals": [{
                "school": {"key": "UG"}, "degree": {"key": "X"}, "catalogYear": {"key": "202510"}}]}]}})
        body = json.loads(req.content)
        if path.endswith("/api/audit"):
            audits.append(body)
            return httpx.Response(200, json=_audit())
        picked = {g["name"]: g["selectedChoices"] for c in body for g in c["goals"]}
        goals, ready = [], True
        for name, keys in order:
            goals.append({"name": name, "isRequired": name not in ("concentration", "minor"),
                          "choices": [{"key": k, "description": k} for k in keys] if ready else [],
                          "selectedChoices": picked.get(name) or []})
            ready = ready and (bool(picked.get(name)) or name in ("concentration", "minor"))
        return httpx.Response(200, json=[{"id": "x", "goals": goals}])

    def purdue():
        return m.MyPurdue({"plan": m.App("plan", auth.Session(cookies={"a": "b"}), None, httpx.MockTransport(handler))})
    base = {"campus": "PWL", "school": "UG", "degree": "CS-BS"}
    with pytest.raises(ValueError, match="Pick a major too. Choices: CS"):
        await purdue().what_if(base, [])
    assert not audits
    chosen, _ = await purdue().what_if({**base, "major": "CS", "minor": "ECON"}, [])
    assert chosen == {"catalogYear": "Fall 2024", "campus": "PWL", "school": "UG", "degree": "CS-BS",
                      "college": "S", "major": "CS", "minor": "ECON"}
    assert audits[0]["degree"] == "CS-BS" and audits[0]["catalogYear"] == "202510"
    assert {(g["code"], g["value"]) for g in audits[0]["goals"]} == {("MAJOR", "CS"), ("MINOR", "ECON"), ("COLLEGE", "S")}


async def test_search_selects_term_once_and_again_after_new_login():
    seen = []

    def handler(req):
        seen.append(req.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json={"success": True, "totalCount": 0, "data": []})
    app = m.App("registration", auth.Session(cookies={"a": "b"}), None, httpx.MockTransport(handler))
    mp = m.MyPurdue({"registration": app})
    await mp.search("202720", txt_subject="ECET")
    await mp.search("202720", txt_subject="MA")
    assert seen == ["search", "resetDataForm", "searchResults", "resetDataForm", "searchResults"]
    app.session = auth.Session(cookies={"a": "c"})
    seen.clear()
    await mp.search("202720", txt_subject="MA")
    assert seen[0] == "search"


async def test_exam_schedule(monkeypatch):
    class P:
        async def events(self):
            return m.parse_events(
                "Name,Section,Type,Title,Day Of Week,First Date,Last Date,Published Start,Published End,Location\n"
                "B 2,1,Final Examination,B,W,12/16/2099,,7:00p,9:00p,ME 1061\n"
                "A 1,1,Lecture,A,T,08/25/2026,12/10/2026,1:30p,2:20p,X\n"
                "A 1,1,Final Examination,A,M,12/14/2020,,3:30p,5:30p,ME 1061\n")
    monkeypatch.setattr(t, "_mp", P())
    out = (await t.exam_schedule())["exams"]
    assert [(e["course"], e["date"], e["over"]) for e in out] == [
        ("A 1", "Mon 2020-12-14", True), ("B 2", "Wed 2099-12-16", False)]


def test_transfer_rows_with_extra_credit_are_joined():
    rows = [{"transferSchool": "Ivy", "transferSubject": "M", "transferCourse": "1", "transferTitle": "Stats",
             "transferCredits": 4, "purdueSubject": "STAT", "purdueCourse": "30100", "purdueCredits": 3},
            {"transferSchool": "", "purdueSubject": "UND", "purdueCourse": "1XXXX", "purdueCredits": 1}]
    assert t._equivalents(rows) == [{"school": "Ivy", "course": "M 1", "title": "Stats", "credits": 4,
                                     "counts_as": "STAT 30100 (3 cr) + UND 1XXXX (1 cr)"}]
