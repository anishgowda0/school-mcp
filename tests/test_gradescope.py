import json
import html as htmllib

import httpx
import pytest

from brightspace_mcp import auth, gradescope as g, server

ACCOUNT = """
<div class="courseList">
  <h2 class="courseList--term">Fall 2026</h2>
  <div class="courseList--coursesForTerm">
    <a class="courseBox" href="/courses/11"><h3 class="courseBox--shortname">CNIT 25501</h3>
      <div class="courseBox--name">OOP Intro</div>
      <div class="courseBox--assignments"><div class="left">25 assignments</div></div></a>
  </div>
  <h2 class="courseList--term">Spring 2026</h2>
  <div class="courseList--coursesForTerm">
    <a class="courseBox" href="/courses/22"><h3 class="courseBox--shortname">ECE 20001</h3>
      <div class="courseBox--name">EE Fundamentals</div></a>
  </div>
</div>"""

ROW_TIMES = """<td><div class="submissionTimeChart"><div class="progressBar--caption">
 <time class="submissionTimeChart--releaseDate" datetime="2026-09-01 00:01:00 -0400">x</time>
 <time class="submissionTimeChart--dueDate" datetime="{due}">x</time><br/>
 <time class="submissionTimeChart--dueDate" datetime="{late}">x</time>
</div></div></td>"""

COURSE = f"""
<meta name="csrf-token" content="CSRF123">
<table id="assignments-student-table"><tbody>
<tr><th><a href="/courses/11/assignments/101/submissions/9001">Lab 1</a></th>
  <td class="submissionStatus"><div class="submissionStatus--score">8.8 / 10.0</div>
  <div class="submissionStatus--warning">23 Hours, 15 Minutes Late</div></td>
  {ROW_TIMES.format(due="2026-09-18 23:59:00 -0400", late="2026-09-25 23:59:00 -0400")}</tr>
<tr><th>Lab 9</th>
  <td class="submissionStatus"><div class="submissionStatus--text">No Submission</div></td>
  {ROW_TIMES.format(due="2026-11-17 23:59:00 -0500", late="2026-11-24 23:59:00 -0500")}</tr>
<tr><th><button class="js-submitAssignment" data-assignment-id="303">Project 5</button></th>
  <td class="submissionStatus"><div class="submissionStatus--text">No Submission</div></td>
  {ROW_TIMES.format(due="2099-01-10 23:59:00 -0500", late="2099-01-12 23:59:00 -0500")}</tr>
</tbody></table>"""

VIEWER = {
    "assignment": {"title": "Lab 1", "submission_format": "code", "due_date": "2026-09-18T23:59",
                   "total_points": "10.0", "regrade_requests_open": True},
    "assignment_submission": {"score": "8.8", "created_at": "2026-09-19T20:14:22-07:00",
                              "lateness_in_words": "23 Hours Late", "status": "processed"},
    "grades_visible": True,
    "questions": [{"id": 2, "numbered_title": "2.1: Code", "weight": "0.5"},
                  {"id": 1, "numbered_title": "1: Autograder", "weight": "1.0"},
                  {"id": 3, "numbered_title": "10: Bonus", "weight": "1.0"}],
    "question_submissions": [
        {"question_id": 2, "score": "0.35", "evaluations": [{"comments": "missing edge case"}]},
        {"question_id": 1, "score": "1.0", "evaluations": []},
        {"question_id": 3, "score": "0.0", "evaluations": []}],
}
SUBMISSION = ('<div data-react-class="AssignmentSubmissionViewer" data-react-props="'
              + htmllib.escape(json.dumps(VIEWER)) + '"></div>')


def test_parse_courses_keeps_terms():
    cs = g.parse_courses(ACCOUNT)
    assert [(c["course_id"], c["short_name"], c["term"]) for c in cs] == [
        (11, "CNIT 25501", "Fall 2026"), (22, "ECE 20001", "Spring 2026")]
    assert cs[0]["assignments"] == "25 assignments" and cs[1]["assignments"] is None


def test_parse_assignments_rows():
    a = g.parse_assignments(COURSE, 11)
    graded, missing, open_ = a
    assert graded["assignment_id"] == 101 and graded["submission_id"] == 9001
    assert graded["score"] == "8.8 / 10.0" and graded["status"] == "Graded"
    assert graded["late"] == "23 Hours, 15 Minutes Late"
    assert graded["due"] == "2026-09-18T23:59:00-04:00" and graded["late_due"] == "2026-09-25T23:59:00-04:00"
    assert missing["assignment_id"] is None and missing["status"] == "No Submission" and missing["late"] is None
    assert open_["assignment_id"] == 303 and open_["can_submit"] is True
    assert open_["url"] == "https://www.gradescope.com/courses/11/assignments/303"


def test_parse_submission_sorted_questions_and_comments():
    s = g.parse_submission(SUBMISSION)
    assert s["format"] == "code" and s["score"] == "8.8" and s["late"] == "23 Hours Late"
    assert [q["question"] for q in s["questions"]] == ["1: Autograder", "2.1: Code", "10: Bonus"]
    assert s["questions"][1]["comments"] == ["missing edge case"]


def make(handler, refresher=None):
    async def none(headless):
        return None
    return g.Gradescope(session=auth.Session(cookies={"_gradescope_session": "s"}, site="gradescope"),
                        refresher=refresher or none, transport=httpx.MockTransport(handler))


async def test_login_redirect_refreshes(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIGHTSPACE_MCP_HOME", str(tmp_path))
    calls = []

    async def refresher(headless):
        calls.append(headless)
        return auth.Session(cookies={"_gradescope_session": "new"}, site="gradescope")

    def handler(req):
        if "_gradescope_session=new" in req.headers.get("cookie", ""):
            return httpx.Response(200, text=ACCOUNT)
        return httpx.Response(302, headers={"location": "https://www.gradescope.com/login"})

    c = make(handler, refresher)
    assert len(await c.courses()) == 2
    assert calls == [True]
    assert (tmp_path / "gradescope_session.json").exists()


async def test_submit_files_and_pdf_requests(tmp_path):
    code = tmp_path / "Main.java"; code.write_text("class Main {}")
    pdf = tmp_path / "hw.pdf"; pdf.write_bytes(b"%PDF-1.4")
    posts = []

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, text=COURSE)
        posts.append(req)
        return httpx.Response(200, json={"success": True, "url": "/courses/11/assignments/303/submissions/77"})

    c = make(handler)
    r = await c.submit(11, 303, [code], "files")
    assert r["submission_url"] == "https://www.gradescope.com/courses/11/assignments/303/submissions/77"
    body = posts[0].content
    assert posts[0].url.path == "/courses/11/assignments/303/submissions"
    assert b'name="authenticity_token"' in body and b"CSRF123" in body
    assert b'name="submission[method]"' in body and b'name="submission[files][]"; filename="Main.java"' in body
    await c.submit(11, 303, [pdf], "pdf")
    assert b'name="pdf_attachment"; filename="hw.pdf"' in posts[1].content
    assert b"submission[method]" not in posts[1].content


def test_method_choice(tmp_path):
    p = tmp_path / "a.pdf"; q = tmp_path / "b.py"
    assert server._gs_method(None, [p]) == "pdf"
    assert server._gs_method("code", [p]) == "files"
    assert server._gs_method(None, [q]) == "files"
    assert server._gs_method(None, [p, q]) == "files"


async def test_gradescope_submit_tool_needs_token(tmp_path, monkeypatch):
    f = tmp_path / "Main.java"; f.write_text("class Main {}")
    posts = []

    def handler(req):
        if req.method == "POST":
            posts.append(req)
            return httpx.Response(302, headers={"location": "/courses/11/assignments/303/submissions/5"})
        return httpx.Response(200, text=COURSE)

    monkeypatch.setattr(server, "_gs", make(handler))
    preview = await server.gradescope_submit(11, 303, [str(f)])
    assert preview["submitted"] is False and not posts
    assert preview["preview"]["assignment"] == "Project 5" and preview["preview"]["upload_as"] == "files"
    wrong = await server.gradescope_submit(11, 303, [str(f)], confirm_token="nope")
    assert wrong["submitted"] is False and not posts
    done = await server.gradescope_submit(11, 303, [str(f)], confirm_token=preview["confirm_token"])
    assert done["submitted"] is True and len(posts) == 1
    assert done["submission_url"] == "https://www.gradescope.com/courses/11/assignments/303/submissions/5"
