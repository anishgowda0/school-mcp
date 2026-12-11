---
name: brightspace
description: Check or act on Purdue Brightspace through the brightspace MCP server - due dates, grades, assignments, announcements, course files, and submitting work. Use when the user runs /brightspace or asks about Brightspace classes, deadlines, grades or turning something in.
argument-hint: [what you want, e.g. "grades in 339" or "submit hw9.pdf to HW9"]
---

Use the `brightspace` MCP server tools for this request: $ARGUMENTS

If the request above is empty, give me a short Brightspace check-in:
1. `upcoming` for the next 7 days: list what's due, soonest first, with course and local due time (America/Indiana/Indianapolis).
2. `list_courses`: only the `current` courses, one line each.
Keep it brief: a list, no commentary.

Rules:
- Find course and assignment IDs yourself with `list_courses` / `list_assignments`; match my course names loosely (e.g. "339" means ECET 33900).
- Show dates in my local time, not UTC.
- Submitting: call `submit_assignment` without a token first and show me the preview (course, assignment, due/close dates, files, comment, any warnings). Only submit after I clearly say yes to that exact preview. Never submit on your own.
- If a tool says I'm not logged in, tell me a login window will open (or to run `brightspace-mcp login`).
- If the brightspace tools aren't available in this session, say so and tell me to start a new session (or restart the app) so the MCP server loads.
