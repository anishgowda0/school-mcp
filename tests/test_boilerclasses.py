import httpx
import pytest

from brightspace_mcp import boilerclasses as b

A_ONLY = [50, 30, 10, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5, 3.8]  # 5% F, 5% withdrew
MIXED = [0, 20, 10, 10, 20, 10, 10, 10, 0, 0, 0, 0, 10, 2.8]


def course(number=33900, title="Signals", terms=("Fall 2025", "Fall 2026"), gpa=None, overall="3.30", **kw):
    return {"subjectCode": "WID", "courseCode": number, "title": title, "detailId": f"WID{number}{title}",
            "credits": [3, 3], "terms": list(terms), "gened": ["WC"], "gpa": gpa or {},
            "overallGpa": {"gpa": overall}, "instructor": {"Fall 2026": ["Daniel Leon-Salas", "Mark Knight"]}, **kw}


TEACHERS = [{"id": "1", "firstName": "Walter", "lastName": "Leon-Salas"},
            {"id": "2", "firstName": "Adis Marshall", "lastName": "Knight"},
            {"id": "3", "firstName": "Mark", "lastName": "Ward"},
            {"id": "4", "firstName": "Frederick", "lastName": "Berry"}]


@pytest.fixture
def site(monkeypatch):
    """Fake boilerclasses.com. `docs` is what search returns; `calls` is what was asked."""
    class Site:
        docs, calls, down = [], [], False
    s = Site()
    s.calls = []

    def handler(req):
        s.calls.append(req.url)
        if s.down:
            return httpx.Response(502)
        if req.url.path == "/api/search":
            return httpx.Response(200, json={"courses": {"total": len(s.docs), "documents": [
                {"id": str(i), "value": d} for i, d in enumerate(s.docs)]}})
        if req.url.path.endswith("searchTeacher"):  # like the real one: any shared word matches
            words = req.url.params["name"].lower().split()
            return httpx.Response(200, json={"prof": [t for t in TEACHERS if any(
                w in f"{t['firstName']} {t['lastName']}".lower() for w in words)]})
        t = next(t for t in TEACHERS if t["id"] == req.url.params["id"])
        return httpx.Response(200, json={"RMPrating": {**t, "avgRating": 4, "avgDifficulty": 3, "numRatings": 9,
                                                       "wouldTakeAgainPercent": -1, "legacyId": 7}})
    monkeypatch.setattr(b, "_bc", b.BoilerClasses(httpx.MockTransport(handler)))
    return s


def test_spread_counts_the_rest_as_other():
    assert b.spread(A_ONLY) == {"A": 90, "B": 0, "C": 0, "D": 0, "F": 5, "other": 5}


def test_names():
    assert b.same_person("Fred Berry", "Frederick Berry")
    assert b.same_person("José Núñez", "Jose Nunez")
    assert not b.same_person("Mark Knight", "Adis Marshall Knight")
    assert not b.same_person("Mark Knight", "Mark Ward")
    assert not b.same_person("Daniel Leon-Salas", "Walter Leon-Salas")
    assert not b.same_person("", "")


async def test_course_grades(site):
    site.docs = [course(gpa={"Walter Leon-Salas": {"Fall 2024": A_ONLY, "Fall 2025": MIXED}}),
                 course(33901, "Signals Lab"), course(title="Old Signals", terms=("Fall 2019",))]
    out = await b.course_grades("wid 339")
    assert out["title"] == "Signals" and out["avg_gpa"] == 3.3 and out["gen_ed"] == ["Written Communication"]
    assert out["by_professor"] == [{"professor": "Walter Leon-Salas", "avg_gpa": 3.3, "semesters": 2,
                                    "last_graded": "Fall 2025",
                                    "percent": {"A": 60, "B": 20, "C": 10, "D": 0, "F": 7.5, "other": 2.5}}]
    # Taught as "Daniel", graded and rated as "Walter": the course's own grades connect them.
    rmp = out["rate_my_professors"]
    assert rmp["Daniel Leon-Salas"]["listed_as"] == "Walter Leon-Salas"
    assert rmp["Daniel Leon-Salas"]["would_take_again_percent"] is None  # -1 means unknown
    assert rmp["Mark Knight"] == "not listed"  # never someone else's score
    assert [v["title"] for v in out["same_number_other_titles"]] == ["Old Signals"]


async def test_course_grades_one_professor(site):
    site.docs = [course(gpa={"Walter Leon-Salas": {"Fall 2025": MIXED}, "Ada Lovelace": {"Fall 2025": A_ONLY}})]
    for who in ("leon", "Daniel Leon-Salas"):
        out = await b.course_grades("WID 33900", who, every_semester=True, ratings=False)
        assert [p["professor"] for p in out["by_professor"]] == ["Walter Leon-Salas"]
    assert out["by_professor"][0]["by_semester"]["Fall 2025"]["avg_gpa"] == 2.8
    assert "No grades on file for Turing" in (await b.course_grades("WID 33900", "Turing", ratings=False))["note"]


async def test_compare_courses_puts_ungraded_last(site):
    site.docs = [course(10000, "None", overall="0.00"), course(20000, "Easy", overall="3.90"), course(30000, "Hard", overall="2.10")]
    out = await b.compare_courses(["WID 100", "WID 300", "WID 200", "WID 200", "WID 999"])
    assert [(c["course"], c["avg_gpa"]) for c in out["courses"]] == [
        ("WID 20000", 3.9), ("WID 30000", 2.1), ("WID 10000", None)]
    assert out["not_found"] == ["WID 99900"]


async def test_find_courses_sends_filters_and_sorts(site):
    site.docs = [course(10000, "B", overall="3.50"), course(20000, "A", overall="3.90")]
    out = await b.find_courses(gen_ed="written communication", min_gpa=3.5, term="Spring 2027", level=210, subject="wid")
    q = site.calls[0].params
    assert (q["gen"], q["gmin"], q["term"], q["levels"], q["sub"]) == ("WC", "3.5", "Spring 2027", "200", "WID")
    assert "Lecture" in q["sched"]  # the site hides everything if this is missing
    assert [c["title"] for c in out["courses"]] == ["A", "B"]
    assert "error" in await b.find_courses()
    assert "Humanities" in (await b.find_courses(gen_ed="underwater"))["error"]


async def test_professor_rating(site):
    assert (await b.professor_rating("Fred Berry"))["listed_as"] == "Frederick Berry"
    out = await b.professor_rating("Mark Knight")
    assert "rating_out_of_5" not in out and out["same_last_name"] == ["Adis Marshall Knight"]


async def test_site_down_is_explained_and_answers_are_cached(site):
    site.docs = [course()]
    await b.compare_courses(["WID 339"])
    await b.compare_courses(["WID 339"])
    assert len(site.calls) == 1
    site.down = True
    assert "may be down" in (await b.course_grades("WID 100"))["error"]
    assert "courses" in await b.compare_courses(["WID 339"])  # still cached
