---
name: school
description: Check or act on Purdue coursework on Brightspace and Gradescope through the "school" MCP server - what's due, grades and scores, assignments, announcements, course files, and submitting work. Use when the user runs /school or asks about their classes, deadlines, grades, Brightspace, Gradescope, or turning something in.
argument-hint: [what you want, e.g. "grades in 339" or "submit Main.java to Lab 10 on gradescope"]
---

Use the `school` MCP tools for this request: $ARGUMENTS

If the request above is empty, give me a short check-in:
1. `due_soon` (7 days): what's due on Brightspace and Gradescope, soonest first, with course, platform and local due time (America/Indiana/Indianapolis). Use each item's `submitted` field: list the ones still to do first, then a short "already done" line for submitted ones. If `submitted` is null, say I should check that one myself (it's a quiz/discussion/outside link).
2. One line per current course (Brightspace `list_courses` current=true).
Keep it brief: a list, no commentary.

Rules:
- Brightspace tools are unprefixed (`list_courses`, `list_assignments`, `get_assignment`, `grades`, `announcements`, `course_content`, `download_file`, `submit_assignment`); Gradescope tools start with `gradescope_`. If I don't say which site, check both where it makes sense (e.g. grades: Brightspace grades plus Gradescope scores).
- Find course and assignment IDs yourself; match course names loosely (e.g. "339" means ECET 33900, "255" means CNIT 25501).
- Show dates in my local time, not UTC.
- Submitting (either site): call the submit tool without a token first and show me the preview (course, assignment, due dates, files, warnings). Only submit after I clearly say yes to that exact preview. Never submit on your own. Afterwards tell me to check it on the site.
- If a tool says I'm not logged in, tell me a login window will open (or to run `brightspace-mcp login` / `brightspace-mcp login gradescope`).
- If the school tools aren't available in this session, say so and tell me to start a new session (or fully restart the app) so the MCP server loads.
