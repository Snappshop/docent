"""Review process rules. Every number the assistant reports is computed here, never by the LLM.

Values below are defaults; change them in git (or the env vars below), not in prompts.

Working calendar (used for SLAs, digests and reminders), from the environment:
  DOCENT_TIMEZONE         IANA name, e.g. Europe/Berlin            (default UTC)
  DOCENT_WORKDAYS         comma-separated day names, e.g. mon,tue   (default mon,tue,wed,thu,fri)
  DOCENT_WORK_START_HOUR  first working hour, 0-23                  (default 9)
  DOCENT_WORK_END_HOUR    end of the working day, 1-24              (default 17)
"""

import math
import os
from datetime import datetime, timedelta
from fnmatch import fnmatch
from zoneinfo import ZoneInfo

_DAY_NUMBERS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}  # datetime.weekday()


def _workdays(value):
    days = [d.strip().lower()[:3] for d in value.split(",") if d.strip()]
    unknown = [d for d in days if d not in _DAY_NUMBERS]
    if unknown or not days:
        raise ValueError(f"DOCENT_WORKDAYS: expected day names like mon,tue,wed; got {value!r}")
    return {_DAY_NUMBERS[d] for d in days}


TIMEZONE = ZoneInfo(os.environ.get("DOCENT_TIMEZONE") or "UTC")
WORKDAYS = _workdays(os.environ.get("DOCENT_WORKDAYS") or "mon,tue,wed,thu,fri")
WORK_START_HOUR = int(os.environ.get("DOCENT_WORK_START_HOUR") or 9)
WORK_END_HOUR = int(os.environ.get("DOCENT_WORK_END_HOUR") or 17)
if not 0 <= WORK_START_HOUR < WORK_END_HOUR <= 24:
    raise ValueError("DOCENT_WORK_START_HOUR must be before DOCENT_WORK_END_HOUR (0-24)")

# Lane label -> first-review SLA (working hours) and approvals the approval rule should require.
LANES = {
    "lane::light": {"sla_hours": 4, "approvals": 1},
    "lane::standard": {"sla_hours": 8, "approvals": 1},
    "lane::sensitive": {"sla_hours": 8, "approvals": 2},
    "lane::hotfix": {"sla_hours": 2, "approvals": 0},
}
DEFAULT_LANE = "lane::standard"

HOTFIX_LANE = "lane::hotfix"
HOTFIX_REVIEWED_LABEL = "hotfix::reviewed"  # set by a human once the post-merge review is done
HOTFIX_FOLLOWUP_HOURS = 8  # working hours after merge

# Accounts whose comments are not a human review action (GitLab project/group bots match "_bot").
BOT_USERNAMES = {"ghost"}

LIGHT_MAX_LINES = 50
LARGE_MR_LINES = 400
# Review-time estimate: added lines are read, removed lines mostly skimmed, generated files skipped.
REVIEW_LINES_PER_MINUTE = 20
REMOVED_LINE_WEIGHT = 0.25
MIN_REVIEW_MINUTES = 2
UNREVIEWED_PATHS = [
    "*.lock", "*lock.json", "*-lock.yaml", "go.sum", "*.min.js", "*.min.css", "*.map", "*.snap", "*.svg",
    "*vendor/*", "*node_modules/*", "*_pb2.py", "*.pb.go", "*generated*",
]

SENSITIVE_PATHS = [
    "*migrations/*", "*.sql",
    ".gitlab-ci.yml", "Dockerfile*", "*/Dockerfile*", "charts/*", "helm/*",
    "*auth*", "*payment*", "*secret*", "*permission*",
]

MIGRATION_PATHS = [
    "*migrations/*", "*migration/*", "*/migrate/*", "db/migrate/*", "alembic/versions/*", "*.sql",
]

TEST_PATHS = [
    "test/*", "tests/*", "*/test/*", "*/tests/*", "spec/*", "*/spec/*", "*/__tests__/*",
    "test_*.py", "*_test.py", "*.test.*", "*.spec.*", "*Test.java", "*Tests.cs", "*_test.go",
]


def _matching_paths(paths, patterns):
    return sorted({p for p in paths if p
                   for pattern in patterns if fnmatch(p.lower(), pattern.lower())})


def sensitive_paths(paths):
    return _matching_paths(paths, SENSITIVE_PATHS)


def migration_paths(paths):
    return _matching_paths(paths, MIGRATION_PATHS)


def test_paths(paths):
    return _matching_paths(paths, TEST_PATHS)


def lane_of(labels):
    """The MR's lane label, or None if it has none."""
    return next((label for label in labels if label in LANES), None)


def is_bot(username):
    return "_bot" in username or username in BOT_USERNAMES


def sla_hours(labels):
    return LANES[lane_of(labels) or DEFAULT_LANE]["sla_hours"]


def estimated_review_minutes(files):
    """Minutes to review `files` ([{path, added, removed}]); lock files and generated code don't count."""
    lines = sum(f["added"] + f["removed"] * REMOVED_LINE_WEIGHT for f in files
                if not any(fnmatch(f["path"].lower(), pattern) for pattern in UNREVIEWED_PATHS))
    return max(MIN_REVIEW_MINUTES, math.ceil(lines / REVIEW_LINES_PER_MINUTE))


def suggest_lane(labels, paths, changed_lines):
    """Deterministic lane signals. The LLM may word these; it does not invent them."""
    current = lane_of(labels)
    sensitive = sensitive_paths(paths)
    reasons = []
    if sensitive:
        suggested = "lane::sensitive"
        reasons.append(f"touches sensitive paths: {', '.join(sensitive[:10])}")
    elif changed_lines > LIGHT_MAX_LINES:
        suggested = "lane::standard"
        reasons.append(f"{changed_lines} changed lines (light lane max is {LIGHT_MAX_LINES})")
    else:
        suggested = "lane::light"
        reasons.append(f"{changed_lines} changed lines, no sensitive paths")
    if changed_lines > LARGE_MR_LINES:
        reasons.append(f"large MR ({changed_lines} lines > {LARGE_MR_LINES}); consider splitting")
    rank = ["lane::light", "lane::standard", "lane::sensitive"]
    mismatch = current is None or (current in rank and rank.index(current) < rank.index(suggested))
    return {"current": current, "suggested": suggested, "mismatch": mismatch, "reasons": reasons}


def working_hours_between(start, end):
    """Working hours between two aware datetimes, counting only WORKDAYS within work hours."""
    start, end = start.astimezone(TIMEZONE), end.astimezone(TIMEZONE)
    total = 0.0
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        if day.weekday() in WORKDAYS:
            open_, close = day.replace(hour=WORK_START_HOUR), day.replace(hour=WORK_END_HOUR)
            overlap = (min(end, close) - max(start, open_)).total_seconds()
            total += max(0.0, overlap) / 3600
        day = (day + timedelta(days=1, hours=2)).replace(hour=0)  # DST-safe step to next midnight
    return round(total, 1)


def add_working_hours(start, hours):
    """The aware datetime (in TIMEZONE) that is `hours` working hours after `start`."""
    at, left = start.astimezone(TIMEZONE), hours * 3600.0
    while True:
        if at.weekday() in WORKDAYS:
            open_, close = at.replace(hour=WORK_START_HOUR, minute=0, second=0, microsecond=0), \
                at.replace(hour=WORK_END_HOUR, minute=0, second=0, microsecond=0)
            at = max(at, open_)
            if at < close:
                step = min(left, (close - at).total_seconds())
                at, left = at + timedelta(seconds=step), left - step
                if left <= 0:
                    return at
        at = (at + timedelta(days=1, hours=2)).replace(hour=0, minute=0, second=0, microsecond=0)


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
