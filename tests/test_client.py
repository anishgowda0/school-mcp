import json

import httpx
import pytest

from brightspace_mcp import auth, server
from brightspace_mcp.client import Brightspace, NotLoggedIn, build_submission

BASE = "https://example.brightspace.com"
VERSIONS = [{"ProductCode": "lp", "LatestVersion": "1.50"},
            {"ProductCode": "le", "LatestVersion": "1.80"}]


def make(handler, session=None, refresher=None):
    async def no_login(headless):
        return None
    return Brightspace(
        base_url=BASE,
        session=session or auth.Session(cookies={"d2lSessionVal": "a"}, csrf="tok"),
        refresher=refresher or no_login,
        transport=httpx.MockTransport(handler),
    )


def test_build_submission_layout():
    body, ctype = build_submission("hi", [("a.txt", b"hello", "text/plain")], boundary="BND")
    assert ctype == "multipart/mixed; boundary=BND"
    parts = body.split(b"--BND")
    assert parts[0] == b"" and parts[-1] == b"--\r\n"
    assert parts[1] == b'\r\nContent-Type: application/json\r\n\r\n{"Text": "hi", "Html": null}\r\n'
    assert parts[2] == (
        b'\r\nContent-Disposition: form-data; name=""; filename="a.txt"\r\n'
        b"Content-Type: text/plain\r\n\r\nhello\r\n"
    )


def test_build_submission_multiple_files_and_quotes():
    body, _ = build_submission("", [("x\"y.pdf", b"%PDF", "application/pdf"),
                                    ("b.bin", b"\x00\x01", "application/octet-stream")],
                               boundary="B")
    assert body.count(b"--B\r\n") == 3
    assert b'filename="x_y.pdf"' in body
    assert b"\x00\x01\r\n--B--" in body


async def test_versions_and_paths():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.url.path)
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        return httpx.Response(200, json=[])

    c = make(handler)
    await c.dropbox_folders(42)
    assert "/d2l/api/le/1.80/42/dropbox/folders/" in seen


async def test_courses_paging_and_filter():
    def handler(req):
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        bm = req.url.params.get("bookmark")
        assert req.url.params["orgUnitTypeId"] == "3"
        if bm is None:
            return httpx.Response(200, json={
                "PagingInfo": {"HasMoreItems": True, "Bookmark": "b1"},
                "Items": [{"OrgUnit": {"Id": 1, "Name": "ECE 201"}, "Access": {"IsActive": True}}]})
        return httpx.Response(200, json={
            "PagingInfo": {"HasMoreItems": False},
            "Items": [{"OrgUnit": {"Id": 2, "Name": "Old"}, "Access": {"IsActive": False}}]})

    c = make(handler)
    assert [x["org_unit_id"] for x in await c.my_courses()] == [1]
    assert [x["org_unit_id"] for x in await c.my_courses(active_only=False)] == [1, 2]


async def test_post_sends_csrf_and_body():
    got = {}

    def handler(req):
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        got["method"] = req.method
        got["path"] = req.url.path
        got["csrf"] = req.headers.get("x-csrf-token")
        got["ctype"] = req.headers.get("content-type")
        got["cookie"] = req.headers.get("cookie")
        got["body"] = req.content
        return httpx.Response(200)

    c = make(handler)
    await c.submit(7, 9, "done", [])
    assert got["method"] == "POST"
    assert got["path"] == "/d2l/api/le/1.80/7/dropbox/folders/9/submissions/mysubmissions/"
    assert got["csrf"] == "tok"
    assert got["ctype"].startswith("multipart/mixed; boundary=")
    assert "d2lSessionVal=a" in got["cookie"]
    assert b'"Text": "done"' in got["body"]


async def test_expired_session_refreshes_once(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIGHTSPACE_MCP_HOME", str(tmp_path))
    calls = []

    async def refresher(headless):
        calls.append(headless)
        return auth.Session(cookies={"d2lSessionVal": "new"}, csrf="t2")

    def handler(req):
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        if "d2lSessionVal=new" in req.headers.get("cookie", ""):
            return httpx.Response(200, json={"FirstName": "A"})
        return httpx.Response(403)

    c = make(handler, refresher=refresher)
    assert (await c.whoami())["FirstName"] == "A"
    assert calls == [True]  # quiet refresh was enough
    assert json.loads((tmp_path / "session.json").read_text())["cookies"]["d2lSessionVal"] == "new"


async def test_not_logged_in_when_refresh_fails():
    def handler(req):
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        return httpx.Response(302, headers={"location": "/d2l/login"})

    c = make(handler)
    with pytest.raises(NotLoggedIn):
        await c.whoami()


async def test_submit_tool_needs_matching_token(tmp_path, monkeypatch):
    f = tmp_path / "hw.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    posts = []

    def handler(req):
        p = req.url.path
        if p == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        if req.method == "POST":
            posts.append(req)
            return httpx.Response(200)
        if p.endswith("/dropbox/folders/9"):
            return httpx.Response(200, json={"Id": 9, "Name": "HW 3", "DueDate": "2026-12-12T04:59:00.000Z"})
        if p.endswith("/enrollments/myenrollments/"):
            return httpx.Response(200, json={"PagingInfo": {}, "Items": [
                {"OrgUnit": {"Id": 7, "Name": "ECE 201"}, "Access": {"IsActive": True}}]})
        return httpx.Response(404)

    monkeypatch.setattr(server, "_bs", make(handler))

    preview = await server.submit_assignment(7, 9, [str(f)], "here")
    assert preview["submitted"] is False and not posts
    assert preview["preview"]["course"] == "ECE 201"
    assert preview["preview"]["files"] == [{"name": "hw.pdf", "bytes": 13}]

    wrong = await server.submit_assignment(7, 9, [str(f)], "here", confirm_token="nope")
    assert wrong["submitted"] is False and not posts

    changed = await server.submit_assignment(7, 9, [str(f)], "other comment",
                                             confirm_token=preview["confirm_token"])
    assert changed["submitted"] is False and not posts

    done = await server.submit_assignment(7, 9, [str(f)], "here",
                                          confirm_token=preview["confirm_token"])
    assert done["submitted"] is True and len(posts) == 1
    assert b"%PDF-1.4 test" in posts[0].content


async def test_submit_missing_file():
    r = await server.submit_assignment(1, 2, ["Z:/nope/missing.pdf"])
    assert "not found" in r["error"]


def test_text_strips_html():
    assert server._text({"Text": "", "Html": "<p>Due <b>Friday</b>&amp; more</p>"}) == "Due Friday & more"


async def test_403_with_live_session_is_not_a_relogin():
    from brightspace_mcp.client import BrightspaceError
    calls = []

    async def refresher(headless):
        calls.append(headless)
        return None

    def handler(req):
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        if req.url.path.endswith("/users/whoami"):
            return httpx.Response(200, json={"FirstName": "A"})
        return httpx.Response(403, json={"Errors": [{"Message": "Not Authorized"}]})

    c = make(handler, refresher=refresher)
    with pytest.raises(BrightspaceError) as e:
        await c.my_grades(5)
    assert e.value.status == 403 and calls == []


async def test_events_send_org_units_and_follow_bookmark():
    seen = []

    def handler(req):
        if req.url.path == "/d2l/api/versions/":
            return httpx.Response(200, json=VERSIONS)
        seen.append(dict(req.url.params))
        if "bookmark" not in req.url.params:
            return httpx.Response(200, json={"Objects": [{"Title": "a"}],
                                             "Next": f"{BASE}/d2l/api/le/1.80/calendar/events/myEvents/?bookmark=x%2By"})
        return httpx.Response(200, json={"Objects": [{"Title": "b"}], "Next": None})

    c = make(handler)
    ev = await c.my_events([1, 2], "s", "e")
    assert [x["Title"] for x in ev] == ["a", "b"]
    assert seen[0]["orgUnitIdsCSV"] == "1,2" and seen[1]["bookmark"] == "x+y"


def test_filename_from_header_is_decoded():
    from brightspace_mcp.client import filename_from
    assert filename_from('attachment; filename=ECET%2027000%20-%20Self%20Reflection.docx') == "ECET 27000 - Self Reflection.docx"
    assert filename_from('attachment; filename="a b.pdf"') == "a b.pdf"
    assert filename_from("attachment; filename=x.pdf; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf") == "résumé.pdf"
    assert filename_from("inline") is None


DROPBOX_PAGE = """<table class="d2l-table"><tr><th>Assignment</th><th>Completion Status</th><th>Score</th></tr>
<tr><th class="d_ich"><a href="/d2l/lms/dropbox/user/folder_submit_files.d2l?db=11&ou=7">PCB</a> Due on Oct 9</th>
  <td class="d_gt"><a href="/d2l/lms/dropbox/user/folders_history.d2l?db=11&ou=7">1 Submission, 1 File</a></td>
  <td class="d_gc">250 / 250 - A+</td><td></td></tr>
<tr><th class="d_ich"><a href="/d2l/lms/dropbox/user/folder_submit_files.d2l?db=22&ou=7">Reflection</a></th>
  <td class="d_gt"><a href="x?db=22">2 Submissions, 3 Files</a></td><td class="d_gc">- / 300 -</td></tr>
<tr><th class="d_ich"><a href="/d2l/lms/dropbox/user/folder_submit_files.d2l?db=33&ou=7">Lab4</a></th>
  <td class="d_gt">Not Submitted</td><td class="d_gc">- / 100 -</td></tr>
</table>"""


def test_parse_dropbox_status():
    from brightspace_mcp.client import parse_dropbox_status
    s = parse_dropbox_status(DROPBOX_PAGE)
    assert s[11] == {"submitted": True, "submissions": 1, "completion": "1 Submission, 1 File", "score": "250 / 250 - A+"}
    assert s[22]["submitted"] is True and s[22]["submissions"] == 2 and s[22]["score"] is None
    assert s[33] == {"submitted": False, "submissions": 0, "completion": "Not Submitted", "score": None}
