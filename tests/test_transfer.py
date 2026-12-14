"""Moving a login from one computer to a server."""
import io
import json
import sys

import pytest

from school_mcp import auth, remote, transfer


@pytest.fixture
def home(tmp_path, monkeypatch):
    jar = []

    async def profile_cookies(add=None):
        jar.extend(add or [])
        return list(jar)
    monkeypatch.setattr(auth, "profile_cookies", profile_cookies)

    def use(name):
        (tmp_path / name).mkdir(exist_ok=True)
        monkeypatch.setenv("SCHOOL_MCP_HOME", str(tmp_path / name))
        jar.clear()
        return jar
    return use


def send(monkeypatch, text):
    monkeypatch.setattr(sys, "stdin", type("In", (), {"buffer": io.BytesIO(text.encode())}))
    return transfer.import_main()


async def test_round_trip(home):
    home("pc").append({"name": "sso", "value": "s3cret"})
    auth.Session(cookies={"a": "1"}, csrf="x", site="brightspace").save()
    auth.Session(cookies={"b": "2"}, site="mypurdue_plan").save()
    data = json.loads(json.dumps(await transfer.export()))
    jar = home("server")
    await transfer.load(data)
    assert jar == [{"name": "sso", "value": "s3cret"}]
    s = auth.Session.load()
    assert (s.cookies, s.csrf) == ({"a": "1"}, "x") and auth.Session.load("mypurdue_plan").cookies == {"b": "2"}
    assert auth.Session.load("gradescope") is None


def test_import_reports_each_site_and_never_the_login(home, monkeypatch, capsys):
    home("server")

    async def check():
        return {"brightspace": True, "gradescope": False}
    monkeypatch.setattr(remote, "check", check)
    good = {"host": auth.host(), "browser": [], "sessions": {
        "brightspace": {"cookies": {"a": "s3cret"}, "csrf": None}, "../../evil": {"cookies": {}, "csrf": None}}}
    assert send(monkeypatch, json.dumps(good)) == 1
    assert "gradescope: NOT signed in" in capsys.readouterr().out
    for bad in ("", "s3cret", '{"host": "s3cret"}', json.dumps({"host": auth.host(), "s3cret": 1}), "[1]"):
        assert send(monkeypatch, bad) == 1
    assert "s3cret" not in capsys.readouterr().out


@pytest.mark.parametrize("path, ok", [
    ("/d2l/home", True), ("/d2l/login?target=x", False),
    (auth.PURDUE_SSO, False), ("/d2l/lp/auth/login/ssoLogin.d2l", False), ("/", False)])
def test_signing_in_is_not_signed_in(path, ok):
    assert auth._bs_logged_in(auth.DEFAULT_HOST + path) is ok
