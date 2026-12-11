# brightspace-mcp

An MCP server that lets Claude read your D2L Brightspace courses and turn in assignments.
It needs **no API key**: you log in once in a real browser window (school SSO and Duo), and
the server reuses that session to call Brightspace's own REST API (Valence), the same API
the Brightspace website uses.

Defaults to `https://purdue.brightspace.com`. For another school, set `BRIGHTSPACE_HOST`.

## Tools

| Tool | What it does |
|---|---|
| `list_courses` | Your courses and their `org_unit_id` |
| `list_assignments` | Assignments in a course, with due dates and attachments |
| `get_assignment` | Full instructions, allowed file types, your past submissions |
| `grades` | Your grade items and final grade (if released) |
| `announcements` | Recent course announcements |
| `course_content` | Modules and topics (files, links) |
| `upcoming` | Calendar events across courses for the next N days |
| `download_file` | Saves a content file or assignment attachment to `~/Downloads/brightspace` |
| `submit_assignment` | Turns in files, in two steps (below) |

### Submitting safely

`submit_assignment` never submits on the first call. Without `confirm_token` it returns a
preview (course, assignment, due date, files and sizes, comment) and a `confirm_token`.
Only a second call with that token submits. The token is tied to the exact course,
assignment, comment and files (including size and modification time), so any change
makes it invalid and you get a new preview.

## Setup (Windows)

```powershell
cd ~\projects\brightspace-mcp
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\brightspace-mcp login
```

`login` opens a Chromium window. Sign in as usual; the window closes on its own once
Brightspace's home page loads. Then register the server with Claude Code:

```powershell
claude mcp add --scope user brightspace -- C:\Users\anish\projects\brightspace-mcp\.venv\Scripts\brightspace-mcp.exe
```

For Codex:

```powershell
codex mcp add brightspace -- C:\Users\anish\projects\brightspace-mcp\.venv\Scripts\brightspace-mcp.exe
```

## How the login works

- The browser profile and session (cookies and CSRF token) are kept in `~/.brightspace-mcp`,
  outside this repository. Your password is never handled or stored here. Treat that folder
  like a password, because anyone with it can act as you on Brightspace until the session ends.
- When the session expires, the server first tries a hidden browser with the saved profile,
  which works while your SSO login is still valid. If that fails, it opens a visible window
  for you to log in again (up to 5 minutes).
- Requests that change something (submissions) send the `X-Csrf-Token` header, as the website does.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

The tests use mocked HTTP. They cover request paths, paging, session refresh, the CSRF header,
the multipart submission body and the preview/confirm flow.

## Caveats

- **The submission format is written from the Valence docs and has not been tried against a
  live Brightspace yet.** Test it on something low-stakes first, and check in Brightspace that
  the submission arrived.
- API versions are read from `/d2l/api/versions/`, with fallback to LP 1.43 / LE 1.74.
- Follow your school's acceptable-use policy. This only does what you could do yourself in the
  browser, and only for your own account.

## Slash command

`skills/brightspace/SKILL.md` is a `/brightspace` command. Copy the folder to `~/.claude/skills/` for
Claude Code (`/brightspace`) or `~/.codex/prompts/` for Codex (`/prompts:brightspace`).
With no arguments it lists what's due this week; otherwise it does what you ask, e.g.
`/brightspace grades in 339`.
