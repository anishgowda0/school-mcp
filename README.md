<p align="center"><img src="assets/icon.png" width="96" alt=""></p>

<h1 align="center">School MCP</h1>

<p align="center"><b>Your whole Purdue student life in Claude and Codex.</b><br>
Brightspace, Gradescope, myPurdue, myPurduePlan and BoilerClasses, from one chat.</p>

<p align="center">
<a href="https://github.com/anishgowda0/school-mcp/releases/latest"><img src="https://img.shields.io/github/v/release/anishgowda0/school-mcp?label=release" alt="release"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
<img src="https://img.shields.io/badge/made%20for-Purdue-CFB991?labelColor=000000" alt="made for Purdue">
<img src="https://img.shields.io/badge/works%20with-Claude%20Desktop%20%C2%B7%20Claude%20Code%20%C2%B7%20Codex-6b5bd6" alt="works with Claude Desktop, Claude Code, Codex">
<img src="https://img.shields.io/badge/platform-Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-lightgrey" alt="Windows, macOS, Linux">
</p>

<p align="center"><img src="assets/demo.gif" width="720" alt="Asking Claude what's due this week: a list across Brightspace and Gradescope showing which items are submitted"><br>
<sub>Example data.</sub></p>

**This week**
- *"What's due this week?"* lists everything on Brightspace and Gradescope, with ✅ submitted / ❌ not yet.
- *"What's my grade in 339?"* gives Brightspace grades plus Gradescope scores per question.
- *"Submit `hw9.pdf` to HW9"* shows a preview first and only submits when you say yes.
- *"When and where are my finals?"*

**Your degree**
- *"What do I still need to graduate?"* reads your myPurduePlan audit and names the exact courses that count.
- *"Plan my last three semesters, 15 credits each"* drafts a plan and tests it against your real audit.
- *"What if I CODO'd to Computer Science?"* or *"added an Economics minor?"* runs a What-If audit.
- *"Show my transcript"* and *"Do I have any holds?"*

**Picking classes**
- *"How hard is STAT 301, and who should I take it with?"* shows past grades by professor and their ratings.
- *"Which of my selectives has the best average GPA?"* compares every option your audit allows.
- *"Find an easy humanities gen-ed for spring with open seats."*
- *"Which Indiana colleges have a class that transfers as Calc 3?"*

**No API keys and nothing to configure.** You log in once with your Purdue account and Microsoft Authenticator in a normal
browser window. The server reuses that login, so it can only do what you could do yourself.

## Install

Pick one. You can re-run it to update.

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
- connect to **Claude Desktop**, **Claude Code** and **Codex**, whichever you have
- add a `/school` command
- open the login windows for Brightspace, Gradescope and myPurdue

Afterwards, fully quit and reopen Claude Desktop, or start a new Claude Code or Codex session.

### Claude Desktop only: double-click

Download **[school-mcp.mcpb](https://github.com/anishgowda0/school-mcp/releases/latest/download/school-mcp.mcpb)**
and open it, or drag it into Claude Desktop → Settings → Extensions. Claude Desktop installs everything
else, and a login window opens the first time you ask something.

## What it can do

| Where | What |
|---|---|
| **Brightspace** | Due dates and whether you submitted, grades, instructions, announcements, course files, submitting work |
| **Gradescope** | Due dates and status, scores per question with comments, submitting PDFs or code |
| **myPurduePlan** | Degree audit, testing future semesters, What-If for a new major or minor, saved plans |
| **myPurdue** | Transcript, midterm and final grades, holds, standing, schedule, finals, class search, textbooks, transfer credit |
| **BoilerClasses** | Past grades by professor, comparing courses, search by gen-ed or GPA, Rate My Professors scores |

### Planning that checks itself

When it tests a plan, it looks at more than the audit does. It flags:
- prerequisites you won't have met by that semester
- courses that count toward nothing in your degree
- courses the audit still lists but Purdue hasn't offered in the last two years
- semesters that are overloaded, or too light to be full-time

It can't register you, drop a class, or save a plan to your record. Nothing here is official, so
confirm your plan with your advisor.

### Submitting safely

Neither submit tool ever submits on the first call. It returns a preview (course, assignment, due
dates, files, warnings) and a one-time token. Only a second call with that token submits, and the
token is tied to the exact assignment and files, so any change needs a new preview. On
Gradescope, a single PDF goes in as a PDF submission, and you may still need to match pages to
questions on the site.

<details>
<summary>All 32 tools</summary>

| Tool | What it does |
|---|---|
| **Coursework** | |
| `due_soon` | Everything due in the next N days on Brightspace **and** Gradescope, soonest first, with submitted yes/no |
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
| **Degree** | |
| `degree_audit` | Degree progress, what's still needed and which courses count |
| `check_degree_plan` | Tests future semesters against your audit: progress, prerequisites, whether courses are really offered |
| `what_if_degree` | Audit against another major, minor or catalog year |
| `saved_degree_plans` | Plans saved in myPurduePlan |
| `transcript` | Unofficial transcript with GPA by term, transfer credit and totals |
| `term_grades` | Midterm and final grades from the registrar |
| `student_profile` | Holds, standing, advisor, registration status, GPA |
| **Classes** | |
| `class_schedule` | Registered classes for any term, with times and rooms |
| `exam_schedule` | Your finals and evening exams |
| `search_classes` | Schedule of classes: open seats, times, instructors, CRNs |
| `class_details` | One section's seats, prerequisites and restrictions |
| `course_info` | Description, prerequisites, whether you meet them, recent terms offered |
| `textbooks` | Books for your classes |
| `transfer_credit` | Courses elsewhere that transfer as a Purdue course |
| `course_grades` | Past grades in a course by professor, plus Rate My Professors scores |
| `compare_courses` | Courses side by side by average GPA |
| `find_courses` | Courses by topic, gen-ed, minimum GPA, term or level |
| `professor_rating` | A professor's Rate My Professors score |
</details>

## Privacy

- Everything runs **on your computer**. It talks only to Purdue's own sites, Gradescope and BoilerClasses.
- BoilerClasses only gets course codes, search words and professor names, never anything about you.
- What you ask for (grades, transcript, audit) goes to the AI app you're using, like anything else in
  your chat.
- Logins are kept in `~/.school-mcp` as a browser profile and session cookies. Your password
  is never seen or stored. Treat that folder like a password, because anyone who copies it can act
  as you until the sessions expire.
- Logins expire now and then. It signs in again by itself when it can, and opens a login window when
  Purdue wants your password or Microsoft Authenticator.

## FAQ

**Is this an official Purdue thing?** No. It's a student project, not affiliated with or endorsed by
Purdue, D2L, Gradescope or BoilerClasses.

**Is this allowed?** It only does what you can already do in your browser, with your own account.
Still, follow Purdue's acceptable-use policy, and remember that submitting is always your call.

**I'm not at Purdue.** The Brightspace and Gradescope tools work at any school that uses them. Run
`school-mcp setup --host https://yourschool.brightspace.com` after installing (or enter your address
in the Claude Desktop extension). The myPurdue and BoilerClasses tools turn themselves off.

**ChatGPT?** ChatGPT can't run servers on your own computer. Codex (OpenAI's coding app and
CLI) can, and the installers set it up.

**Something looks wrong?** These sites change without notice, so please
[open an issue](https://github.com/anishgowda0/school-mcp/issues). Leave out grades and ID numbers.

## Uninstall

1. Remove `school` from each app you use:
   - Claude Code: `claude mcp remove school --scope user`
   - Codex: `codex mcp remove school`
   - Claude Desktop: Settings → Extensions, or Settings → Desktop app → Extensions → Edit config.
2. Delete these folders:
   - the install folder: `%LOCALAPPDATA%\school-mcp`, or `~/.local/share/school-mcp`
   - `~/.school-mcp` (`~/.brightspace-mcp` before version 0.3)
   - `~/.claude/skills/school`, and `~/.codex/prompts/school.md`

## Running it on a server

`school-mcp serve 8102` serves the same tools over HTTP, for a computer that's always on. Install it
with `pip install ".[remote]"`.

**It has no login of its own** and only listens on localhost. Put something that checks who's asking
in front of it, and never expose the port directly: whoever reaches it can act as you at Purdue.

In this mode, files are read, downloaded and submitted only from one folder, and a tool call never
opens a login window. The easiest way to sign in is from your own computer: this opens the login
windows there, then sends the logins to the server (as the user that runs it, with the same settings):

```bash
school-mcp send-login ssh you@server school-mcp import-login
```

You can also sign in on the server's own screen, from `/admin/login`. The settings are environment
variables: `SCHOOL_MCP_FILES` (the folder), `SCHOOL_MCP_FILES_URL`, `SCHOOL_MCP_LOGIN_URL` and
`SCHOOL_MCP_SCREEN_URL` (links shown to you), and `SCHOOL_MCP_BROWSER` (a browser to use).

**Signing in from a phone (optional).** Run `school-mcp credentials` on the server, as the user that
runs it, to save your school username and password in a file only that user can read. When a session
expires, a request then signs in by itself and Claude asks you for the 6-digit code in your
Microsoft Authenticator app; you send the code in the chat and Claude passes it to `enter_code`.
Without saved credentials nothing changes. `school-mcp credentials --clear` removes them.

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
- **myPurdue** is several apps behind one sign-in (Degree Works, Banner, UniTime and others). The
  server makes the same requests their pages make, with a separate session for each.
- **BoilerClasses** has a public JSON API. Its data is refreshed weekly and comes from
  [BoilerGrades](https://github.com/eduxstad/boiler-grades). Answers are cached for an hour.
- The `/school` command lives in `src/school_mcp/skill/SKILL.md`; `PURDUE.md` is added for Purdue.
- The tests use mocked HTTP and made-up pages.

Page changes on any of these sites can break the parts that read them. Issues and pull requests are welcome.

## Credits

Course grades and ratings come from [BoilerClasses](https://boilerclasses.com) and
[BoilerGrades](https://boilergrades.com), both built by Purdue students.

## License

[MIT](LICENSE)
