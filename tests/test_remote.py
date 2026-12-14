"""Remote mode: one files folder, no windows from tool calls, and login only from the login page."""
import io
import zipfile

import httpx
import pytest
from mcp.server.mcpserver import MCPServer

from school_mcp import auth, remote, server
from school_mcp.client import NotLoggedIn


@pytest.fixture
def remote_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("SCHOOL_MCP_REMOTE", "1")
    monkeypatch.setenv("SCHOOL_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SCHOOL_MCP_FILES", str(tmp_path / "files"))
    monkeypatch.setenv("SCHOOL_MCP_FILES_URL", "https://x.test/files")
    monkeypatch.setenv("SCHOOL_MCP_LOGIN_URL", "https://x.test/login")
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "session.json").write_text("secret cookies")
    return auth.files_dir()


async def test_only_the_files_folder_can_be_read_or_submitted(remote_mode):
    secret = remote_mode.parent / "home" / "session.json"
    for bad in (str(secret), "../home/session.json", "..", ".", "", "nope.txt", "a\0b"):
        assert remote.resolve(bad) is None
        assert "error" in await remote.read_file(bad)
        for r in (await server.submit_assignment(1, 2, [bad]), await server.gradescope_submit(1, 2, [bad])):
            assert "Not in the server's files folder" in r["error"]
    try:
        (remote_mode / "link.txt").symlink_to(secret)
    except OSError:  # Windows without developer mode
        return
    assert remote.resolve("link.txt") is None


async def test_save_read_list(remote_mode):
    assert (await remote.save_text_file("../hw.py", "print('é')\n"))["name"] == ".._hw.py"
    assert "error" in await remote.save_text_file("../hw.py", "x")
    assert (await remote.read_file(".._hw.py"))["text"] == "print('é')\n"
    assert remote.resolve(str(remote_mode / ".._hw.py"))
    assert [f["name"] for f in (await remote.list_files())["files"]] == [".._hw.py"]


async def test_long_text_comes_in_parts(remote_mode):
    (remote_mode / "a.txt").write_text("x" * (remote.MAX_TEXT + 5))
    first = await remote.read_file("a.txt")
    last = await remote.read_file("a.txt", first["next_start"])
    assert len(first["text"]) == remote.MAX_TEXT and last["text"] == "xxxxx" and last["next_start"] is None


async def test_office_and_binary(remote_mode):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:p><w:r><w:t>Hi &amp; </w:t><w:t xml:space='preserve'>bye</w:t></w:r></w:p>")
    (remote_mode / "a.docx").write_bytes(buf.getvalue())
    assert (await remote.read_file("a.docx"))["text"] == "Hi & bye"
    (remote_mode / "b.bin").write_bytes(b"\0\1")
    assert "error" in await remote.read_file("b.bin")


async def test_tool_calls_never_open_a_window(remote_mode):
    assert await auth.browser_login(headless=False) is None
    assert await auth.gradescope_login(headless=False) is None


def test_login_error_says_where_to_go(remote_mode, monkeypatch):
    assert "https://x.test/login" in str(NotLoggedIn("Run `school-mcp login`"))
    monkeypatch.delenv("SCHOOL_MCP_REMOTE")
    assert str(NotLoggedIn("Run `school-mcp login`")) == "Run `school-mcp login`"


async def test_login_page_may_open_windows_but_tools_still_may_not(remote_mode, monkeypatch):
    allowed = []

    async def login(headless, *a):
        if not headless:
            allowed.append(auth.may_open_window.get())
            return auth.Session(cookies={"a": "b"}, site="test")
        return None
    monkeypatch.setattr(auth, "browser_login", login)
    monkeypatch.setattr(auth, "gradescope_login", login)
    monkeypatch.setattr(auth, "mypurdue_login", lambda name, headless: login(headless))
    mcp = MCPServer("t")
    remote.register(mcp)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(mcp.streamable_http_app()),
                                 base_url="http://127.0.0.1:8102") as c:
        assert "Start sign-in" in (await c.get("/admin/login")).text and not allowed
        r = await c.post("/admin/login")
        assert r.status_code == 303 and r.headers["location"] == "login"
        await remote._login_task
        assert "Signed in to myPurdue, Brightspace, Gradescope" in (await c.get("/admin/login")).text
    assert len(allowed) == 2 + len(auth.MYPURDUE_APPS) and all(allowed)
    assert not auth.may_open_window.get()
