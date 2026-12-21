# ✨ Features

- [Chat with the assistant](#-chat-with-the-assistant)
- [Personal DMs](#-personal-dms)
- [Scheduled channel posts](#-scheduled-channel-posts)
- [Rules that apply everywhere](#-rules-that-apply-everywhere)
- [MCP tools](#-mcp-tools)
- [Notifier internals](#-notifier-internals)
- [GitLab load](#-gitlab-load)

## 💬 Chat with the assistant

DM the bot, or @mention it in an allowed channel. It replies in the language you write in.

| Ask | Tool behind it |
|---|---|
| "What can I ask about?" | `my_projects` |
| "My reviews" / "anything for me?" | `pending_reviews(mine=true)`: MRs waiting for you, with waiting time, SLA and estimated minutes |
| "What's waiting for review?" / "…for @bob?" | `pending_reviews` |
| "Which MRs are past SLA?" | `sla_breaches` |
| "Which hotfixes still need their post-merge review?" | `hotfix_followups` |
| "Summarize group/repo!42" | `mr_overview`: what it does, where to start reading, where the risk is, lane check |
| "Does !42 touch the payment flow?" / "What changed in `x.py`?" | `mr_diff`, `mr_overview` |
| "What did reviewers say on !42?" | `mr_discussions` |
| "Rewrite this review comment kindly: …" | none (text only) |

Slash commands: `/help`, `/whoami`, `/new` (fresh conversation), `/stop`. Everything else is locked, so nobody can
re-enable a tool or switch the model from chat.

It **cannot** approve, merge, label, assign or comment, and it has no shell, files or web access.

## 🔔 Personal DMs

Sent only to people in `access`, and only about their projects. They're short and quiet on purpose, and
written from plain-code templates. The only AI text is the 🤖 summary line.

| When | DM |
|---|---|
| ~1 min after a **review request** or **assignment** | Who asked, a 🤖 2–3 sentence summary (what it changes, where the risk is), then: `+added −removed in N files`, estimated review minutes, pipeline status, lane and first-review deadline in working hours, and a lane warning if one applies |
| ~1 min after an MR **leaves draft** | Same, to its pending reviewers and assignees (not the author) |
| ~1 min after your MR is **approved** | One line |
| ~1 min after a **push resets your approval** | One line to each approver whose approval was reset. Needs *Remove all approvals when commits are added* in the project settings. |
| ~1 min after a **comment** on your MR, a **reply** in your thread, or your thread being **resolved** | One line: who, and which MR. **Never the comment text.** Bots are ignored. At most one per person per MR every 15 minutes (comments and replies share a window; resolves have their own). |
| **Workdays 09:00** | One digest: MRs waiting for your review, plus MRs assigned to you that someone else opened. Oldest first, with waiting time, SLA status and minutes. Nothing is sent if nothing is waiting. |
| **Workdays 11:00 / 15:00** | One nudge per MR when it passes its first-review SLA. Never repeated, and skipped if the morning digest already showed it. |

Example review-request DM:

```text
👀 @alice wants your eyes on this one
Add price lookup cache · my-group/backend!42

> 🤖 Adds a Redis cache in front of the price lookup and a migration for the new TTL column.
> The risk is in the invalidation path when prices change mid-checkout.

📏 +184 −12 in 6 files · ⏱️ ~10 min review · 🟢 pipeline success
🏷️ no lane yet (counts as lane::standard) · ⏳ first review due Tue 14:00 (8h SLA)
⚠️ Heads-up: touches sensitive paths: db/migrations/0042_ttl.sql, so maybe lane::sensitive?

💬 Want the 30-second version? Just say "summarize my-group/backend!42"
```

Reply in the DM (*"summarize my-group/backend!42"*) and the assistant answers.

## 📣 Scheduled channel posts

When `chat.homeChat` is set, these are posted there for the `access.scheduled` projects, on workdays:
morning digest 09:00, hotfix follow-up 10:00, SLA nudge 11:00 and 15:00. Nothing is posted when there's nothing to report.
See [`agent/jobs.sh`](../agent/jobs.sh).

## 📏 Rules that apply everywhere

- **Drafts are never waiting for review.** They get no review-request or assignment DM, and they're left out of the digest, the SLA nudges and "my reviews". The DM comes when the MR is marked ready.
- **Ball in your court.** An MR you already commented on (or requested changes on) drops off your list until the author answers by commenting, pushing commits or resolving your thread. "My reviews" and the digest both use this rule.
- **One DM per person per MR per poll.** Someone made reviewer and assignee at once gets one DM.
- **Working hours.** SLAs and waiting times count only working hours on workdays, in your timezone ([configuration](configuration.md#deployment-settings)).
- **A missed slot still runs.** If the notifier was down at 09:00, the digest goes out later the same working day. Each slot runs once.
- **No per-person judgement.** Pending reviews are a to-do list, not a performance metric. Nothing ranks or compares people.

## 🛠️ MCP tools

All tools are read-only (`readOnlyHint: true`) and scoped to the caller's projects.

| Tool | Returns |
|---|---|
| `my_projects` | Projects the caller may ask about |
| `pending_reviews(mine, reviewer)` | Open, non-draft MRs waiting for review, with facts, SLA and estimates |
| `reviewer_load` | Current review workload per team member: pending reviews, estimated minutes, SLA breaches and oldest wait, scoped to the caller's projects |
| `sla_breaches` | Open MRs past their first-review SLA with no review action |
| `hotfix_followups` | Merged hotfixes (last 30 days) missing their post-merge review label |
| `mr_overview(project, iid)` | Metadata, description, files, review status, approvals, SLA and the lane check |
| `mr_diff(project, iid, path)` | Unified diff (truncated if huge) |
| `mr_discussions(project, iid)` | Human comments, oldest first |

`reviewer_load` returns the current review workload for every team member, scoped to the projects the caller may see. It is read-only: it only reads MRs, reviewers, diffs and notes, and never assigns or modifies anything in GitLab. Every reviewer appears, even with zero pending reviews, and the list is sorted with the most loaded reviewer first.

| Field | Meaning |
|---|---|
| `pending_reviews` | Open, non-draft MRs where the person is a requested reviewer and the review is still waiting (review state pending, and the ball isn't in the author's court) |
| `total_estimated_minutes` | Sum of `estimated_review_minutes` across those MRs (same rule as the digest, from `policy.py`) |
| `past_sla` | Pending reviews whose first-review SLA (working hours) has been breached |
| `oldest_waiting_hours` | Longest working-hours wait among the pending MRs, using the configured working calendar |
| `computed_at` | Timestamp when the workload was calculated |

Example response:

```json
{
  "computed_at": "2026-12-21T10:00:00+00:00",
  "reviewers": [
    {
      "username": "alice",
      "person": "alice",
      "mention": "@alice",
      "pending_reviews": 3,
      "total_estimated_minutes": 90,
      "past_sla": 1,
      "oldest_waiting_hours": 14.5
    }
  ]
}
```

docent-mcp also serves `/events` and `/waiting` for the notifier. These are **not** MCP tools, so the model can't call them.

## 🗃️ Notifier internals

The notifier keeps its state in three Postgres tables, created on start:

| Table | Purpose |
|---|---|
| `docent_notifier_cursor` | Where the last poll ended, so deploys and restarts leave no gap |
| `docent_notifier_runs` | Which reminder slots (digest, SLA) already ran each day |
| `docent_notifications` | The outbox: one row per DM. Deduplicates, retries a failed DM on each poll for ~20 minutes, and serves as the audit trail. `last_error` says why a DM failed. Rows older than 90 days are deleted. |

```sql
select recipient, kind, ref, sent_at, attempts, last_error
from docent_notifications order by created_at desc limit 20;
```

## 📈 GitLab load

GitLab calls grow with activity, not with the number of repositories:

| What | GitLab calls |
|---|---|
| Notifier, each minute | 1 instance-wide MR list + 1 per allowed MR touched in the last ~3 minutes (+1 `/discussions` read for a new thread reply or resolved thread) |
| "My reviews" | 1 instance-wide list + ~3 per MR waiting for that person |
| Digest and SLA nudge | 1 per repo + ~3 per open MR, in parallel (`GITLAB_CONCURRENCY`, default 8). 50 repos with 150 MRs take seconds. |

Every call retries 429 and 5xx responses up to 3 times, and truncated listings are logged. If a system note mentions
review, assign or approve but its wording isn't recognised, docent-mcp logs `unrecognised system note`. A GitLab
upgrade that changes the wording then shows up in the logs instead of the DMs silently stopping.
