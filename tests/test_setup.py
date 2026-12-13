import json

from school_mcp import auth, setup_cmd as s


def test_normalize_host():
    assert s.normalize_host("purdue.brightspace.com") == "https://purdue.brightspace.com"
    assert s.normalize_host("https://purdue.brightspace.com/d2l/home/6824") == "https://purdue.brightspace.com"
    assert s.normalize_host(" https://x.edu/ ") == "https://x.edu"


def test_host_from_saved_config(tmp_path, monkeypatch):
    monkeypatch.setenv("SCHOOL_MCP_HOME", str(tmp_path))
    monkeypatch.delenv("BRIGHTSPACE_HOST", raising=False)
    assert auth.host() == auth.DEFAULT_HOST
    (tmp_path / "config.json").write_text(json.dumps({"brightspace_host": "https://u.brightspace.com/"}))
    assert auth.host() == "https://u.brightspace.com"
    monkeypatch.setenv("BRIGHTSPACE_HOST", "https://env.example.com")
    assert auth.host() == "https://env.example.com"


def _win_env(tmp_path):
    return {"APPDATA": str(tmp_path / "Roaming"), "LOCALAPPDATA": str(tmp_path / "Local")}


def test_desktop_paths_prefers_existing_files(tmp_path):
    env = _win_env(tmp_path)
    data = tmp_path / "Local/Claude-Data/claude_abc"
    data.mkdir(parents=True)
    (data / "claude_desktop_config.json").write_text("{}")
    classic = tmp_path / "Roaming/Claude"
    classic.mkdir(parents=True)
    (classic / "claude_desktop_config.json").write_text("{}")
    paths = s.desktop_config_paths(home=tmp_path, env=env)
    assert paths == [data / "claude_desktop_config.json", classic / "claude_desktop_config.json"]


def test_desktop_paths_creates_in_app_folder(tmp_path):
    env = _win_env(tmp_path)
    assert s.desktop_config_paths(home=tmp_path, env=env) == []  # no Claude Desktop
    (tmp_path / "Local/Claude-Data/claude_abc").mkdir(parents=True)
    assert s.desktop_config_paths(home=tmp_path, env=env) == [
        tmp_path / "Local/Claude-Data/claude_abc/claude_desktop_config.json"]


def test_register_desktop_keeps_other_settings(tmp_path):
    p = tmp_path / "claude_desktop_config.json"
    p.write_text(json.dumps({"preferences": {"x": 1},
                             "mcpServers": {"other": {"command": "o"}, "brightspace": {"command": "old"}}}))
    s.register_desktop(p, r"C:\venv\Scripts\school-mcp.exe")
    d = json.loads(p.read_text())
    assert d["preferences"] == {"x": 1}
    assert d["mcpServers"] == {"other": {"command": "o"},
                               "school": {"command": r"C:\venv\Scripts\school-mcp.exe", "args": []}}
    assert (tmp_path / "claude_desktop_config.json.bak-school-mcp").exists()
    s.register_desktop(p, "new.exe")  # re-run: replaces, backup kept from the first run
    assert json.loads(p.read_text())["mcpServers"]["school"]["command"] == "new.exe"
    assert "brightspace" in json.loads((tmp_path / "claude_desktop_config.json.bak-school-mcp").read_text())["mcpServers"]


def test_skill_texts():
    t = s.skill_text()
    assert t.startswith("---\nname: school") and "$ARGUMENTS" in t and "Purdue" not in t
    c = s.chat_skill_text()
    assert "$ARGUMENTS" not in c and "argument-hint" not in c and "typed /school" in c


def test_install_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("SCHOOL_MCP_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(s.shutil, "which", lambda name: None)
    (tmp_path / ".claude/skills/brightspace").mkdir(parents=True)
    (tmp_path / ".claude/skills/brightspace/SKILL.md").write_text("through the brightspace MCP server")
    (tmp_path / ".claude/skills/tennis").mkdir(parents=True)
    (tmp_path / ".codex").mkdir()
    done = s.install_skills(home=tmp_path)
    assert (tmp_path / ".claude/skills/school/SKILL.md").exists()
    assert not (tmp_path / ".claude/skills/brightspace").exists()  # our old skill replaced
    assert (tmp_path / ".claude/skills/tennis").exists()           # others untouched
    assert (tmp_path / ".codex/prompts/school.md").exists()
    assert (tmp_path / "state/school-skill.zip").exists() and len(done) == 3


def test_setup_without_register_or_login(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SCHOOL_MCP_HOME", str(tmp_path))
    assert s.main(["--host", "my.brightspace.com/d2l/home", "--yes", "--no-login", "--no-register"]) == 0
    assert json.loads((tmp_path / "config.json").read_text()) == {"brightspace_host": "https://my.brightspace.com"}


def test_skill_text_for_purdue():
    for t in (s.skill_text(purdue=True), s.chat_skill_text(purdue=True)):
        assert "check_degree_plan" in t and "login mypurdue" in t
        assert "degree audit" in t.split("---")[1]  # the description, so Claude knows when to use it
    assert "check_degree_plan" not in s.skill_text()


def test_old_login_folder_is_moved(tmp_path, monkeypatch):
    monkeypatch.delenv("SCHOOL_MCP_HOME", raising=False)
    monkeypatch.delenv("BRIGHTSPACE_MCP_HOME", raising=False)
    monkeypatch.setattr(auth.Path, "home", lambda: tmp_path)
    (tmp_path / ".brightspace-mcp").mkdir()
    (tmp_path / ".brightspace-mcp/session.json").write_text('{"cookies": {"a": "b"}}')
    assert auth.state_dir() == tmp_path / ".school-mcp"
    assert auth.Session.load().cookies == {"a": "b"}
    assert not (tmp_path / ".brightspace-mcp").exists()
    # A leftover old folder never replaces the current one.
    (tmp_path / ".brightspace-mcp").mkdir()
    assert auth.Session.load().cookies == {"a": "b"}


def test_old_login_folder_in_use(tmp_path, monkeypatch):
    monkeypatch.delenv("SCHOOL_MCP_HOME", raising=False)
    monkeypatch.delenv("BRIGHTSPACE_MCP_HOME", raising=False)
    monkeypatch.setattr(auth.Path, "home", lambda: tmp_path)
    (tmp_path / ".brightspace-mcp").mkdir()

    def locked(self, target):
        raise PermissionError("in use")
    monkeypatch.setattr(auth.Path, "rename", locked)
    assert auth.state_dir() == tmp_path / ".brightspace-mcp"
