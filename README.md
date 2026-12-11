# brightspace-mcp (the `school` MCP server)

One MCP server for **Brightspace and Gradescope**. It lets Claude (or Codex) see what's due,
read grades and scores, download course files and turn in work on both sites.

It needs **no API keys**. You log in once in a real browser window (Purdue SSO and Duo), and
the server reuses that session:
- **Brightspace:** calls Brightspace's own REST API (Valence), which the website itself uses.
- **Gradescope:** has no student API, so the server reads the same pages the site shows you.

Brightspace defaults to `https://purdue.brightspace.com`. For another school, set `BRIGHTSPACE_HOST`.

## Tools

| Tool | What it does |
|---|---|
| `due_soon` | Everything due in the next N days on **both** sites, soonest first |
| **Brightspace** | |
| `list_courses` | Your courses and their `org_unit_id` (this term first) |
| `list_assignments` | Assignments in a course, with due dates and attachments |
| `get_assignment` | Full instructions, attachments, links, submission settings |
| `grades` | Your grade items and final grade (if released) |
| `announcements` | Recent course announcements |
| `course_content` | Modules and topics (files, links) |
| `upcoming` | Calendar events across courses for the next N days |
| `download_file` | Saves a content file or assignment attachment to `~/Downloads/brightspace` |
| `submit_assignment` | Turns in files, in two steps (below) |
| **Gradescope** | |
| `gradescope_courses` | Your courses (newest term, or all) |
| `gradescope_assignments` | Status or score, lateness, due and late-due dates |
| `gradescope_submission` | Total and per-question scores, grader comments, lateness |
| `gradescope_submit` | Turns in files, in two steps (below) |

### Submitting safely

Neither submit tool submits on the first call. Without `confirm_token` it returns a preview
(course, assignment, due dates, files and sizes, warnings) and a `confirm_token`. Only a
second call with that token submits. The token is tied to the exact assignment and files
(including size and modification time), so any change makes it invalid and you get a new preview.

On Gradescope, a single PDF is uploaded as a PDF submission. You may still need to match pages
to questions on gradescope.com. Anything else, or any file sent to a code assignment, is
uploaded as files.

## Setup (Windows)

```powershell
cd ~\projects\brightspace-mcp
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\brightspace-mcp login
.\.venv\Scripts\brightspace-mcp login gradescope
```

Each `login` opens a Chromium window. Sign in as usual, and the window closes on its own once
you're in. Both use the same browser profile, so after one Purdue login the other is often instant.

Register the server:

```powershell
claude mcp add --scope user school -- C:\Users\anish\projects\brightspace-mcp\.venv\Scripts\brightspace-mcp.exe
```

```powershell
codex mcp add school -- C:\Users\anish\projects\brightspace-mcp\.venv\Scripts\brightspace-mcp.exe
```

For Claude Desktop, add it under `mcpServers` in its config (Settings → Desktop app →
Extensions → Edit config), then fully quit and reopen the app:

```json
"mcpServers": { "school": { "command": "C:\\Users\\anish\\projects\\brightspace-mcp\\.venv\\Scripts\\brightspace-mcp.exe", "args": [] } }
```

## `/school` command

- `skills/school/SKILL.md`: copy the folder to `~/.claude/skills/` for Claude Code (`/school`),
  or the file to `~/.codex/prompts/school.md` for Codex (`/prompts:school`).
- `chat-skill/school/SKILL.md`: zip the `school` folder and upload it as a skill to use it in
  Claude chat.

With no arguments it lists what's due this week on both sites. Otherwise it does what you ask,
e.g. `/school grades in 339`.

## How the login works

- The browser profile and sessions (cookies and Brightspace's CSRF token) are kept in
  `~/.brightspace-mcp`, outside this repository. Your password is never handled or stored here.
  Treat that folder like a password: anyone with it can act as you until the sessions end.
- When a session expires, the server first tries a hidden browser with the saved profile,
  which works while your SSO login is still valid. If that fails, it opens a visible window
  for you to log in again (up to 5 minutes).

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

The tests use mocked HTTP and made-up pages. They cover request paths, paging, session refresh,
CSRF handling, page parsing, both upload formats and the preview/confirm flow.

## Caveats

- **Neither submit tool has been tried live yet.** The Brightspace format follows the Valence
  docs. The Gradescope upload follows the site's own forms and how other open-source clients do
  it. Test on something low-stakes first, and check on the site that the submission arrived.
- Gradescope can change its pages at any time, which can break the page reading.
- Follow your school's acceptable-use policy. This only does what you could do yourself in the
  browser, and only for your own account.
