import asyncio

import pytest

from school_mcp import auth, signin


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SCHOOL_MCP_HOME", str(tmp_path))
    for d in (signin._pending, signin._numbers, signin._seen, signin._code_futs):
        d.clear()


def test_credentials_roundtrip_and_clear():
    assert signin.get_credentials() is None
    signin.save_credentials("a@purdue.edu", "pw")
    assert signin.get_credentials() == ("a@purdue.edu", "pw")
    signin.clear_credentials()
    assert signin.get_credentials() is None


async def test_code_flow_asks_then_signs_in():
    got = []

    async def start(ui):
        got.append(await ui.code())
        return "session"

    with pytest.raises(signin.ApprovalNeeded) as e:
        await signin.run("bs", start)
    assert "enter_code" in str(e.value)
    # still waiting: asking again doesn't start a second sign-in
    with pytest.raises(signin.ApprovalNeeded):
        await signin.run("bs", start)
    assert "Signed in" in await signin.enter_code("123 456")
    assert got == ["123456"]
    assert await signin.run("bs", start) == "session"  # the retry picks up the result
    assert not signin._pending


async def test_number_flow_asks_then_retry_succeeds():
    async def start(ui):
        ui.number("47")
        await asyncio.sleep(0.2)
        return "session"

    with pytest.raises(signin.ApprovalNeeded) as e:
        await signin.run("bs", start)
    assert "47" in str(e.value)
    assert await signin.run("bs", start) == "session"


async def test_failed_sign_in_says_so():
    async def start(ui):
        return None

    with pytest.raises(signin.AutoSignInFailed):
        await signin.run("bs", start)


async def test_enter_code_with_nothing_waiting():
    assert "Nothing is waiting" in await signin.enter_code("111111")


async def test_not_used_without_saved_password(monkeypatch):
    monkeypatch.setenv("SCHOOL_MCP_REMOTE", "1")
    called = []

    async def inner(*a):
        called.append(a[-1])  # ui
        return None

    monkeypatch.setattr(auth, "_login_inner", inner)
    assert await auth._login("u", "b", lambda u: True, True, None, "brightspace") is None
    assert called == [None]  # plain quiet login, as before


def test_prompts_reach_the_model():
    # The SDK shows the model only ToolError messages; anything else becomes "Error executing tool".
    from mcp.server.mcpserver.exceptions import ToolError
    assert issubclass(signin.ApprovalNeeded, ToolError) and issubclass(signin.AutoSignInFailed, ToolError)
