"""BoilerClasses (boilerclasses.com): past grade distributions by professor, course search by
average GPA or gen-ed, and Rate My Professors scores. A public site run by Purdue students, so
there's no login; only course codes, search words and professor names are ever sent to it."""
from __future__ import annotations

import re
import time
import unicodedata
from typing import Any

import httpx

from .mypurdue import parse_course, pick, term_code, term_name

BASE = "https://boilerclasses.com"
CACHE_SECONDS = 3600
SOURCE = ("From BoilerClasses (Purdue public-records grades, via BoilerGrades). Each section counts equally. "
          "'other' is withdrawals, incompletes and pass/fail, which the GPA leaves out. Past grades "
          "don't predict yours.")

# The site always sends every level and class type; leaving one out hides those courses.
LEVELS = [str(n) for n in range(100, 1000, 100)]
KINDS = ["Clinic", "Distance Learning", "Experiential", "Individual Study", "Laboratory",
         "Laboratory Preparation", "Lecture", "Practice Study Observation", "Presentation",
         "Recitation", "Research", "Studio"]
GEN_EDS = [{"key": k, "description": d} for k, d in (
    ("BSS", "Behavioral/Social Science"), ("Civics Literacy", "Civics Literacy"), ("Humanities", "Humanities"),
    ("JEDI", "JEDI"), ("OC", "Oral Communication"), ("IL", "Information Literacy"),
    ("QR", "Quantitative Reasoning"), ("Science", "Science"), ("STS", "Science Technology and Society"),
    ("WC", "Written Communication"))]
WEST_LAFAYETTE = "U2Nob29sLTc4Mw=="  # Rate My Professors' id for the main campus


class BoilerClassesError(Exception):
    pass


# ------------------------------------------------------------------ parsing
def spread(row: list[float]) -> dict[str, float]:
    """13 grade percentages (A+ ... F) -> share of As, Bs, Cs, Ds and Fs. They don't reach 100:
    the rest of the class withdrew, took an incomplete, or was pass/fail."""
    out = {letter: round(sum(row[i:i + 3]), 1) for i, letter in ((0, "A"), (3, "B"), (6, "C"), (9, "D"))}
    return out | {"F": round(row[12], 1), "other": round(max(100 - sum(row[:13]), 0), 1)}


def _average(rows: list[list[float]]) -> list[float]:
    return [sum(col) / len(rows) for col in zip(*rows)]


def _term_key(term: str) -> str:
    try:
        return term_code(term)
    except ValueError:
        return ""


def professors(course: dict, every_term: bool = False) -> list[dict]:
    """Grade history per professor, most recently graded first."""
    out = []
    for name, terms in (course.get("gpa") or {}).items():
        rows = {t: r for t, r in terms.items() if len(r) == 14}
        if not rows:
            continue
        mean = _average(list(rows.values()))
        order = sorted(rows, key=_term_key, reverse=True)
        p: dict[str, Any] = {"professor": name, "avg_gpa": round(mean[13], 2), "percent": spread(mean),
                             "semesters": len(rows), "last_graded": order[0]}
        if every_term:
            p["by_semester"] = {t: {"avg_gpa": rows[t][13], "percent": spread(rows[t])} for t in order}
        out.append(p)
    out.sort(key=lambda p: _term_key(p["last_graded"]), reverse=True)
    return out


def overall(course: dict) -> float | None:
    g = course.get("overallGpa")  # gpa 0 is how the site says "no grades"
    try:
        return (float(g["gpa"]) or None) if isinstance(g, dict) else None
    except (KeyError, TypeError, ValueError):
        return None


def summary(course: dict) -> dict:
    rows = [r for terms in (course.get("gpa") or {}).values() for r in terms.values() if len(r) == 14]
    low, high = (course.get("credits") or [None, None])[:2]
    terms = sorted(course.get("terms") or [], key=_term_key)
    last = terms[-1] if terms else None
    return {
        "course": f"{course.get('subjectCode')} {course.get('courseCode')}", "title": course.get("title"),
        "credits": high if low == high else f"{low} to {high}",
        "avg_gpa": overall(course), "percent": spread(_average(rows)) if rows else None,
        "gen_ed": [next((g["description"] for g in GEN_EDS if g["key"] == k), k) for k in course.get("gened") or []],
        "last_listed": last,
        "professors_then": (course.get("instructor") or {}).get(last) or [],
        "link": f"{BASE}/detail/{course.get('detailId')}",
    }


def _plain(name: str) -> list[str]:
    """'José Núñez-Cruz' -> ['jose', 'nunezcruz']"""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return [w for w in (re.sub(r"[^a-z]", "", part) for part in ascii_.split()) if w]


def _last_first(name: str) -> tuple[str, list[str]]:
    words = _plain(name)
    return (words[-1], words[:-1]) if words else ("", [])


def same_person(name: str, other: str) -> bool:
    """Same last name and a matching first name; Fred/Frederick counts."""
    last, firsts = _last_first(name)
    last2, firsts2 = _last_first(other)
    return bool(last) and last == last2 and any(
        x == y or (min(len(x), len(y)) >= 3 and (x.startswith(y) or y.startswith(x)))
        for x in firsts for y in firsts2)


def same_last(name: str, names: list[str]) -> list[str]:
    last = _last_first(name)[0]
    return [n for n in names if last and _last_first(n)[0] == last]


# ------------------------------------------------------------------ client
class BoilerClasses:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(base_url=BASE, transport=transport, timeout=20,
                                       headers={"User-Agent": "school-mcp"})
        self._cache: dict[tuple, tuple[float, Any]] = {}

    async def get(self, path: str, **params: Any) -> Any:
        key = (path, tuple(sorted(params.items())))
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        try:
            r = await self._http.get(path, params=params)
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise BoilerClassesError(f"Couldn't get data from BoilerClasses ({type(e).__name__}); "
                                     "the site may be down.") from e
        self._cache[key] = (time.monotonic() + CACHE_SECONDS, data)
        return data

    async def search(self, q: str = "", limit: int = 25, **filters: Any) -> tuple[int, list[dict]]:
        params = {"q": q, "sub": "", "term": "", "gen": "", "cmin": 0, "cmax": 18,
                  "levels": ",".join(LEVELS), "sched": ",".join(KINDS), "maxlim": limit, **filters}
        found = (await self.get("/api/search", **params)).get("courses") or {}
        return found.get("total") or 0, [d["value"] for d in found.get("documents") or []]

    async def course(self, subject: str, number: str) -> list[dict]:
        """Every course with this number, newest first (topics courses have many titles)."""
        _, found = await self.search(f"{subject} {number}", 100, sub=subject)
        same = [c for c in found if str(c.get("courseCode")).zfill(5) == number.zfill(5)]
        # Newest term first; among those, the one with the longest grade history.
        same.sort(key=lambda c: (max(map(_term_key, c.get("terms") or [""])),
                                 sum(len(t) for t in (c.get("gpa") or {}).values())), reverse=True)
        return same

    async def teachers(self, name: str) -> list[dict]:
        found = (await self.get("/api/ratings/searchTeacher", name=name, id=WEST_LAFAYETTE)).get("prof") or []
        return [{**t, "name": f"{t.get('firstName')} {t.get('lastName')}"} for t in found if t]

    async def rating(self, *names: str) -> dict | None:
        """Rate My Professors score for a person known by any of these names. The site answers a
        search with anyone sharing a first name, so only a first-and-last match is accepted."""
        for name in names:
            for query in (name, name.split()[-1] if name.split() else name):
                who = next((t for t in await self.teachers(query) if same_person(name, t["name"])), None)
                if who:
                    return _rating((await self.get("/api/ratings/getTeacher", id=who["id"])).get("RMPrating") or {})
        return None


def _rating(r: dict) -> dict:
    n = r.get("numRatings") or 0
    again = r.get("wouldTakeAgainPercent")
    return {
        "listed_as": f"{r.get('firstName')} {r.get('lastName')}", "department": r.get("department"),
        "rating_out_of_5": r.get("avgRating") if n else None,
        "difficulty_out_of_5": r.get("avgDifficulty") if n else None,
        "would_take_again_percent": round(again) if n and again is not None and again >= 0 else None,
        "number_of_ratings": n,
        "link": f"https://www.ratemyprofessors.com/professor/{r.get('legacyId')}"}


# ------------------------------------------------------------------ tools
_bc: BoilerClasses | None = None
MAX_RATINGS = 8


def bc() -> BoilerClasses:
    global _bc
    if _bc is None:
        _bc = BoilerClasses()
    return _bc


async def _run(coro) -> Any:
    try:
        return await coro
    except (BoilerClassesError, ValueError) as e:
        return {"error": str(e)}


async def course_grades(course: str, professor: str | None = None, every_semester: bool = False,
                        ratings: bool = True) -> Any:
    """How students have actually done in a Purdue course, by professor: average GPA and share of
    As/Bs/Cs/Ds/Fs (from BoilerClasses). Use it for "how hard is X" or "who should I take for X".

    professor: part of a name, to show only them. every_semester=True adds each semester.
    ratings=True adds Rate My Professors scores for whoever teaches it in the newest listed term.
    This is class history, not the user's own grades (that's term_grades, grades or transcript)."""
    async def go():
        subject, number, _ = parse_course(course)
        versions = await bc().course(subject, number)
        if not versions:
            raise ValueError(f"BoilerClasses has no course {subject} {number}.")
        main = versions[0]
        out = summary(main)
        profs = professors(main, every_semester)
        graded = [p["professor"] for p in profs]
        if professor:
            words = _plain(professor)
            hits = [n for n in graded if all(any(w in x for x in _plain(n)) for w in words)]
            # Purdue lists some people by middle name in one place and first name in another.
            hits = hits or same_last(professor, graded)
            profs = [p for p in profs if p["professor"] in hits]
        out["by_professor"] = profs
        if professor and not profs:
            out["note"] = f"No grades on file for {professor} in this course."
        elif not profs:
            out["note"] = "No grades on file for this course."
        if ratings:
            who = [p["professor"] for p in profs] if professor else [n for n in out["professors_then"] if n != "TBA"]
            out["rate_my_professors"] = {}
            for name in who[:MAX_RATINGS]:
                try:
                    # The same course's grades may list them under another first name.
                    also = same_last(name, graded)
                    out["rate_my_professors"][name] = await bc().rating(
                        name, *(also if len(also) == 1 else [])) or "not listed"
                except BoilerClassesError:
                    out["rate_my_professors"][name] = "lookup failed"
        if len(versions) > 1:
            out["same_number_other_titles"] = [
                {"title": v.get("title"), "avg_gpa": overall(v), "last_listed": summary(v)["last_listed"]}
                for v in versions[1:11]]
        return {**out, "source": SOURCE}
    return await _run(go())


async def compare_courses(courses: list[str]) -> Any:
    """Compare Purdue courses side by side, highest average GPA first: GPA, share of As, credits,
    when each was last listed and who taught it. Good for choosing among a requirement's options
    from degree_audit. Up to 40 courses. An option with no grades is listed last."""
    async def go():
        if len(courses) > 40:
            raise ValueError("Compare up to 40 courses at a time.")
        rows, missing = [], []
        for subject, number in dict.fromkeys(parse_course(c)[:2] for c in courses):
            versions = await bc().course(subject, number)
            if not versions:
                missing.append(f"{subject} {number}")
                continue
            s = summary(versions[0])
            s["percent_A"] = (s.pop("percent") or {}).get("A")
            if len(versions) > 1:
                s["note"] = f"{len(versions)} titles share this number; this is the newest."
            rows.append(s)
        rows.sort(key=lambda r: -1 if r["avg_gpa"] is None else r["avg_gpa"], reverse=True)
        return {"courses": rows, "not_found": missing or None, "source": SOURCE}
    return await _run(go())


async def find_courses(
    query: str = "",
    subject: str | None = None,
    gen_ed: str | None = None,
    min_gpa: float | None = None,
    term: str | None = None,
    level: int | None = None,
    credits: float | None = None,
    limit: int = 25,
) -> Any:
    """Find Purdue courses by topic, subject, gen-ed and average GPA, highest GPA first.
    E.g. gen_ed="Humanities", min_gpa=3.5, term="Spring 2027" for an easier humanities class.

    gen_ed: Behavioral/Social Science, Civics Literacy, Humanities, JEDI, Oral Communication,
    Information Literacy, Quantitative Reasoning, Science, Science Technology and Society,
    Written Communication. level like 300. With min_gpa, courses with no grades are left out.
    For open seats and times use search_classes; whether it counts for the user's degree, degree_audit."""
    async def go():
        f: dict[str, Any] = {}
        if subject:
            f["sub"] = subject.strip().upper()
        if gen_ed:
            f["gen"] = pick(GEN_EDS, gen_ed, "gen-ed")["key"]
        if term:
            f["term"] = term_name(term_code(term))
        if level:
            f["levels"] = str(level // 100 * 100)
        if credits is not None:
            f["cmin"] = f["cmax"] = credits
        if min_gpa is not None:
            f["gmin"], f["gmax"] = min_gpa, 4
        if not (query or f):
            raise ValueError("Say what to look for: a topic, subject, gen-ed, term or minimum GPA.")
        # The site returns at most 100, unsorted, so rank what it gives before cutting the list.
        _, found = await bc().search(query, 100, view="card", **f)
        if not query:
            found.sort(key=lambda c: overall(c) or 0, reverse=True)
        rows = []
        for c in found[:max(limit, 1)]:
            s = summary(c)
            s.pop("percent"), s.pop("gen_ed")  # not in these results
            rows.append(s)
        return {
            "courses": rows, "shown": len(rows), "found": f"{len(found)}{'+' if len(found) >= 100 else ''}",
            "order": "best match first" if query else "highest average GPA first",
            "note": "The site stops at 100 matches; add a filter to see the rest." if len(found) >= 100 else None,
            "source": SOURCE}
    return await _run(go())


async def professor_rating(name: str) -> Any:
    """A Purdue West Lafayette professor's Rate My Professors score: rating, difficulty, would take
    again. Student opinions, often from few ratings: always mention how many."""
    async def go():
        found = await bc().rating(name)
        if found:
            return found
        others = await bc().teachers(name.split()[-1]) if name.split() else []
        return {"note": f"{name} isn't on Rate My Professors at Purdue under that name.",
                "same_last_name": [f"{t['name']}" for t in others
                                   if same_last(name, [t["name"]])] or None}
    return await _run(go())


TOOLS = (course_grades, compare_courses, find_courses, professor_rating)


def register(mcp) -> None:
    for fn in TOOLS:
        mcp.tool()(fn)
