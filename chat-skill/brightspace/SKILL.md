---
name: brightspace
description: Check or act on Purdue Brightspace through the local "brightspace" MCP server - what's due, grades, assignments, announcements, course files, and submitting work. Use when the user types /brightspace or asks about their Brightspace classes, deadlines, grades, or turning something in.
---

Use the `brightspace` MCP tools to do what the user asked.

If they just typed /brightspace with nothing else, give a short check-in:
1. `upcoming` for the next 7 days: what's due, soonest first, with course and local due time (America/Indiana/Indianapolis).
2. `list_courses`: only the `current` courses, one line each.
Keep it brief: a list, no commentary.

Rules:
- Find course and assignment IDs yourself with `list_courses` / `list_assignments`; match course names loosely (e.g. "339" means ECET 33900).
- Show dates in local time, not UTC.
- Submitting: call `submit_assignment` without a token first and show the preview (course, assignment, due/close dates, files, comment, warnings). Only submit after the user clearly says yes to that exact preview. Never submit on your own.
- If a tool says they're not logged in, tell them a login window will open on their laptop (or to run `brightspace-mcp login`).
- If the brightspace tools aren't available, say so: the server only runs in the Claude desktop app on their laptop, and the app must be fully restarted after it's added.
