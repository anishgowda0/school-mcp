<p align="center"><img src="assets/icon.png" width="96" alt=""></p>

<h1 align="center">School MCP</h1>

<p align="center"><b>Brightspace + Gradescope for Claude and Codex.</b><br>
What's due (and whether you already submitted it), grades, course files, and turning in work, from one chat.</p>

<p align="center">
<a href="https://github.com/anishgowda0/school-mcp/releases/latest"><img src="https://img.shields.io/github/v/release/anishgowda0/school-mcp?label=release" alt="release"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
<img src="https://img.shields.io/badge/works%20with-Claude%20Desktop%20%C2%B7%20Claude%20Code%20%C2%B7%20Codex-6b5bd6" alt="works with Claude Desktop, Claude Code, Codex">
<img src="https://img.shields.io/badge/platform-Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-lightgrey" alt="Windows, macOS, Linux">
</p>

<p align="center"><img src="assets/demo.gif" width="720" alt="Asking Claude what's due this week: a list across Brightspace and Gradescope showing which items are submitted"><br>
<sub>Example data.</sub></p>

Ask things like:
- *"What's due this week?"* shows everything due on both sites, with ✅ submitted / ❌ not yet.
- *"What's my grade in 339?"* gives Brightspace grades plus Gradescope scores per question.
- *"Download the files for HW9"* saves the attachments and course files.
- *"Submit `hw9.pdf` to HW9"* shows a preview first and only submits when you say yes.

**No API keys and nothing to configure.** You log in once in a normal browser window with your
school's SSO and Duo. The server reuses that session, so it can only do what you could do yourself.

## Install

Pick one. Each sets up Brightspace and Gradescope, and you can re-run it to update.

### Windows (one command)

Paste into PowerShell:

```powershell
irm https://raw.githubusercontent.com/anishgowda0/school-mcp/main/install.ps1 | iex
```

### macOS / Linux (one command)

```bash
curl -fsSL https://raw.githubusercontent.com/anishgowda0/school-mcp/main/install.sh | bash
```

Both commands:
- find Python 3.10+, or install it on Windows (Homebrew on Mac)
- ask for your school's Brightspace address (Purdue's is the default)
- connect to **Claude Desktop**, **Claude Code** and **Codex**, whichever you have
- add a `/school` command
- open the login windows

Afterwards, fully quit and reopen Claude Desktop, or start a new Claude Code or Codex session.

### Claude Desktop only: double-click

Download **[school-mcp.mcpb](https://github.com/anishgowda0/school-mcp/releases/latest/download/school-mcp.mcpb)**
and open it, or drag it into Claude Desktop → Settings → Extensions. Enter your Brightspace address
when asked. Claude Desktop installs everything else, and a login window opens the first time
you ask something.

## What it can do

| | Brightspace | Gradescope |
|---|---|---|
| What's due, and whether you submitted it | ✅ | ✅ |
| Grades and scores | ✅ grade items and final grade | ✅ total and per-question, with comments |
| Assignment instructions and attachments | ✅ | |
| Announcements | ✅ | |
| Course files (download) | ✅ | |
| Submit work (preview first, you approve) | ✅ | ✅ PDF or files |

<details>
<summary>All 14 tools</summary>

| Tool | What it does |
|---|---|
| `due_soon` | Everything due in the next N days on **both** sites, soonest first, with submitted yes/no |
| `list_courses` | Brightspace courses (this term first) |
| `list_assignments` | Assignments with due dates, attachments, submitted or not, and score |
| `get_assignment` | Full instructions, attachments, links, submission status |
| `grades` | Grade items and final grade (if released) |
| `announcements` | Recent course announcements |
| `course_content` | Modules and topics (files, links) |
| `upcoming` | Brightspace calendar for the next N days |
| `download_file` | Saves a course file or attachment to `~/Downloads/brightspace` |
| `submit_assignment` | Turns in files on Brightspace (preview first) |
| `gradescope_courses` | Gradescope courses (newest term, or all) |
| `gradescope_assignments` | Status or score, lateness, due and late-due dates |
| `gradescope_submission` | Total and per-question scores, grader comments |
| `gradescope_submit` | Turns in files on Gradescope (preview first) |
</details>

### Submitting safely

Neither submit tool ever submits on the first call. It returns a preview (course, assignment, due
dates, files, warnings) and a one-time token. Only a second call with that token submits, and the
token is tied to the exact assignment and files, so any change needs a new preview. On
Gradescope, a single PDF goes in as a PDF submission, and you may still need to match pages to
questions on the site.

## Privacy

- Everything runs **on your computer**. It talks only to your Brightspace and to Gradescope.
- Logins are kept in `~/.brightspace-mcp` as a browser profile and session cookies. Your password
  is never seen or stored. Treat that folder like a password, because anyone who copies it can act
  as you until the sessions expire.
- Logins expire now and then. A login window opens when one is needed.

## FAQ

**Does it work at my school?** If your school uses Brightspace (D2L), yes: enter its address when
asked. Gradescope works for everyone. It has been used mostly at Purdue so far, so please
[open an issue](https://github.com/anishgowda0/school-mcp/issues) if something looks off at yours.

**ChatGPT?** ChatGPT can't run servers on your own computer. Codex (OpenAI's coding app and
CLI) can, and the installers set it up.

**Is this allowed?** It only does what you can already do in your browser, with your own account.
Still, follow your school's acceptable-use policy, and remember that submitting is always your call.

## Uninstall

1. Remove `school` from each app you use:
   - Claude Code: `claude mcp remove school --scope user`
   - Codex: `codex mcp remove school`
   - Claude Desktop: Settings → Extensions, or Settings → Desktop app → Extensions → Edit config.
2. Delete these folders:
   - the install folder: `%LOCALAPPDATA%\school-mcp`, or `~/.local/share/school-mcp`
   - `~/.brightspace-mcp`
   - `~/.claude/skills/school`, and `~/.codex/prompts/school.md`

## Development

```bash
git clone https://github.com/anishgowda0/school-mcp && cd school-mcp
python -m venv .venv && .venv/bin/pip install -e ".[dev]"   # Windows: .venv\Scripts\...
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest
.venv/bin/school-mcp setup                 # register this checkout with your apps
python scripts/build_mcpb.py               # build dist/school-mcp.mcpb (needs Node.js)
```

- **Brightspace** uses its REST API (Valence) with your session. Submission status comes from
  Brightspace's own assignments page, because the API hides it from students.
- **Gradescope** has no student API, so the server reads the same pages the site shows you.
- The `/school` command lives in `src/brightspace_mcp/skill/SKILL.md`.
- The tests use mocked HTTP and made-up pages.

Page changes on either site can break the parts that read pages. Issues and pull requests are welcome.

## License

[MIT](LICENSE)
