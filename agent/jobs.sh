# Scheduled jobs — source of truth is git. Sourced by entrypoint.sh after jobs.json is wiped.
# Schedules are in DOCENT_TIMEZONE (config.yaml `timezone`), on DOCENT_WORKDAYS.
# Output goes to the home chat (DOCENT_HOME_CHAT) on the active platform. "[SILENT]" = post nothing.
# Tone: casual and friendly, like a teammate (see SOUL.md Style); numbers still copied exactly.

# DOCENT_WORKDAYS (mon,tue,...) as cron day-of-week numbers (sun=0).
DAYS=$("$PYTHON" -c 'import os; n = dict(sun=0, mon=1, tue=2, wed=3, thu=4, fri=5, sat=6); print(",".join(str(n[d.strip().lower()[:3]]) for d in os.environ["DOCENT_WORKDAYS"].split(",") if d.strip()))')

job() { "$HERMES" cron create "$1" "$3" --name "$2" --deliver "$DOCENT_GATEWAY_PLATFORM" --failure-deliver local >/dev/null; }

job "0 9 * * $DAYS" morning-digest \
"Morning review digest. Call pending_reviews with no arguments.
If count is 0, reply exactly [SILENT].
Otherwise post one casual, friendly message (start with a short good-morning): a one-line total (MRs waiting, estimated_review_minutes_total), then group
MRs by reviewer whose state is unreviewed, review_started or unapproved (written as their `mention`); MRs with no such
reviewer go under 'Needs a reviewer'. For each MR: link with title, lane (or 'no lane label'),
working_hours_waiting / sla_working_hours, estimated_review_minutes, and mark SLA breaches.
Copy numbers exactly. No per-person totals or comparisons."

job "0 11,15 * * $DAYS" sla-nudge \
"SLA check. Call sla_breaches.
If count is 0, reply exactly [SILENT].
Otherwise post a short, casual, blame-free nudge, like a teammate tapping a shoulder: each MR as a link with title, lane,
working_hours_waiting vs sla_working_hours, and the pending reviewers by their `mention`
(or 'needs a reviewer' if none). Copy numbers exactly."

job "0 10 * * $DAYS" hotfix-followup \
"Hotfix follow-up. Call hotfix_followups and keep only items where overdue is true.
If none, reply exactly [SILENT].
Otherwise post a short, casual reminder: each hotfix as a link with title, the author's `mention`, merged_at and
working_hours_since_merge vs followup_due_working_hours. Say, in a friendly way, that someone should do the post-merge
review and then add the label given in done_label. Copy numbers exactly."
