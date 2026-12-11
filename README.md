# School MCP: Brightspace + Gradescope for Claude and Codex

One MCP server (`school`) for **Brightspace and Gradescope**. Ask Claude or Codex "what's due
this week?", "what's my grade in 339?" or "submit this PDF to HW9". It sees what's due and
whether you've already turned it in, reads grades and scores, downloads course files and
submits work (always with a preview you approve first).

No API keys: you log in once in a normal browser window (your school's SSO and Duo), and the
server reuses that session, so it can only do what you can do yourself.

## Install (Windows)

Paste this into PowerShell:

```powershell
irm https://raw.githubusercontent.com/anishgowda0/brightspace-mcp/main/install.ps1 | iex
```

It will:
- find Python 3.10+, or install it for you (no admin needed)
- install the server into `%LOCALAPPDATA%\school-mcp`
- ask for your Brightspace address (default `https://purdue.brightspace.com`)
- connect it to **Claude Code**, **Codex** and **Claude Desktop**, whichever you have
- add a `/school` command
- open login windows for Brightspace and Gradescope

Then fully quit and reopen Claude Desktop (tray icon → Quit), or start a new Claude Code or Codex
session. **To update, run the same command again.**

Logins expire now and then. The server opens a login window when it needs one, or you can run:

```powershell
& "$env:LOCALAPPDATA\school-mcp\venv\Scripts\school-mcp.exe" login
```
```powershell
& "$env:LOCALAPPDATA\school-mcp\venv\Scripts\school-mcp.exe" login gradescope
```

## Tools

| Tool | What it does |
|---|---|
| `due_soon` | Everything due in the next N days on **both** sites, soonest first, with submitted yes/no |
| **Brightspace** | |
| `list_courses` | Your courses (this term first) |
| `list_assignments` | Assignments with due dates, attachments, submitted or not, and score |
| `get_assignment` | Full instructions, attachments, links, submission status |
| `grades` | Your grade items and final grade (if released) |
| `announcements` | Recent course announcements |
| `course_content` | Modules and topics (files, links) |
| `upcoming` | Calendar events for the next N days |
| `download_file` | Saves a course file or assignment attachment to `~/Downloads/brightspace` |
| `submit_assignment` | Turns in files (preview first, below) |
| **Gradescope** | |
| `gradescope_courses` | Your courses (newest term, or all) |
| `gradescope_assignments` | Status or score, lateness, due and late-due dates |
| `gradescope_submission` | Total and per-question scores, grader comments |
| `gradescope_submit` | Turns in files (preview first, below) |

### Submitting safely

Neither submit tool submits on the first call. It returns a preview (course, assignment, due
dates, files, warnings) and a `confirm_token`. Only a second call with that token submits, and
the token is tied to the exact assignment and files, so any change needs a new preview.

On Gradescope, a single PDF is uploaded as a PDF submission. You may still need to match pages to
questions on gradescope.com.

## Privacy

- Logins are kept in `~/.brightspace-mcp`: a browser profile and session cookies. Your password
  is never seen or stored by this code. Treat that folder like a password, because anyone who
  copies it can act as you until the sessions expire.
- The server runs only on your computer and talks only to your Brightspace and to Gradescope.

## Uninstall

1. Remove `school` from your apps:
   - Claude Code: `claude mcp remove school --scope user`
   - Codex: `codex mcp remove school`
   - Claude Desktop: Settings → Desktop app → Extensions → Edit config, and delete the `school` entry.
2. Delete these folders:
   - `%LOCALAPPDATA%\school-mcp`
   - `~/.brightspace-mcp`
   - `~/.claude/skills/school`, and `~/.codex/prompts/school.md`

## Development

```powershell
git clone https://github.com/anishgowda0/brightspace-mcp; cd brightspace-mcp
py -m venv .venv; .\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\school-mcp setup     # register this checkout instead of the installed copy
```

- **Brightspace** uses its REST API (Valence) with your session cookies and CSRF token. Submission
  status comes from Brightspace's own assignments page, because the API hides it from students.
- **Gradescope** has no student API, so the server reads the same pages the site shows you.
- The `/school` command lives in `src/brightspace_mcp/skill/SKILL.md`.
- The tests use mocked HTTP and made-up pages.

## Caveats

- **Neither submit tool has been tried live yet.** The Brightspace one follows the Valence docs;
  the Gradescope one follows the site's upload forms. Test on something low-stakes first and
  check on the site that it arrived.
- Gradescope and Brightspace page changes can break the parts that read pages.
- Follow your school's acceptable-use policy.
