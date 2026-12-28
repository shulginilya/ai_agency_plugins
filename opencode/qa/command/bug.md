---
description: Write a bug report a developer can reproduce on the first try, and file it as a ticket labelled "QA testing".
model: claude-sonnet-5-5
---

Report a bug: $ARGUMENTS

Follow the `bug-reporting` skill:

1. Reproduce it twice from a clean start. If it's intermittent, count how often it fails.
2. Cut the steps down to the shortest path that still fails.
3. Write the report in the skill's format: title, severity with its reason, where it was
   found, build and environment, steps, expected versus actual, frequency, evidence, and
   what was ruled out.
4. Check that it isn't already filed, then create the ticket with
   `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/ticket-management/scripts/tickets.py create --title ... --body-file ... --label "QA testing" --create-missing-labels`.
   In a conversation, show the report first and create it after a yes.
