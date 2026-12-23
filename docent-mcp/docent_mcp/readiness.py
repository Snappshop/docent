"""Deterministic merge request readiness analysis from read-only GitLab data.

Every readiness decision is computed here from fields GitLab returned. Missing,
unsupported or malformed data is reported explicitly and never treated as a
satisfied check.
"""

import urllib.error

from docent_mcp import gitlab, policy

_PIPELINE_STATUS = {
    "success": "passed", "passed": "passed",
    "failed": "failed",
    "running": "running",
    "pending": "pending", "created": "pending", "waiting_for_resource": "pending",
    "preparing": "pending", "scheduled": "pending",
    "canceled": "canceled", "cancelled": "canceled",
    "skipped": "skipped", "manual": "manual",
}
_KNOWN_PIPELINE = set(_PIPELINE_STATUS.values())
_DETAILED_MERGEABLE = {"mergeable"}
_PENDING_MERGE_CHECKS = {"checking", "unchecked"}
_CONFLICT_MERGE_STATUS = {"conflict", "cannot_be_merged"}
_MERGEABLE_MERGE_STATUS = {"can_be_merged"}


def _issue(code, message, **evidence):
    issue = {"code": code, "message": message}
    if evidence:
        issue["evidence"] = evidence
    return issue


def _str_or_none(value):
    return value if isinstance(value, str) else None


def _int_or_none(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _failure_reason(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return f"http_{exc.code}"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, ValueError):
        return "invalid_response"
    return "connection_error"


def _approvals(status, reason=None, required=None, received=None, satisfied=None):
    remaining = max(0, required - received) if required is not None and received is not None else None
    return {"state": status, "required": required, "received": received, "remaining": remaining,
            "satisfied": satisfied, "reason": reason}


def parse_approvals(data):
    """Approval counts from GitLab's /approvals response."""
    if not isinstance(data, dict):
        return _approvals("partial", "invalid_response")
    approved = data.get("approved_by")
    required = _int_or_none(data.get("approvals_required"))
    if required is not None and required < 0:
        required = None
    received, malformed = None, False
    if isinstance(approved, list):
        approvers = set()
        for entry in approved:
            user = entry.get("user") if isinstance(entry, dict) else None
            ident = (user.get("username") or user.get("id")) if isinstance(user, dict) else None
            if ident is None:
                malformed = True
                continue
            approvers.add(ident)
        if not malformed:
            received = len(approvers)
    else:
        malformed = True
    if malformed or required is None or received is None:
        return _approvals("partial", "malformed_fields",
                          required=required, received=None if malformed else received)
    return _approvals("available", None, required, received, received >= required)


def parse_discussions(data):
    """Discussion summary from GitLab's /discussions response.

    Only notes marked resolvable and not resolved make a discussion unresolved;
    ordinary comments, system notes and resolved threads do not.
    """
    if not isinstance(data, list):
        return {"state": "partial", "total": None, "unresolved": None, "all_resolved": None,
                "reason": "invalid_response"}
    total = unresolved = malformed = 0
    for discussion in data:
        notes = discussion.get("notes") if isinstance(discussion, dict) else None
        if not isinstance(notes, list):
            malformed += 1
            continue
        total += 1
        has_unresolved = False
        for note in notes:
            if not isinstance(note, dict):
                malformed += 1
                continue
            if note.get("resolvable") is True and note.get("resolved") is not True:
                has_unresolved = True
        if has_unresolved:
            unresolved += 1
    return {"state": "partial" if malformed else "available",
            "total": total, "unresolved": unresolved,
            "all_resolved": None if malformed else unresolved == 0,
            "reason": "malformed_notes" if malformed else None}


def parse_changes(data):
    """Changed-file counts and path signals from GitLab's /diffs response."""
    if not isinstance(data, list):
        return {"state": "partial", "total_files": None, "added": None, "modified": None, "deleted": None,
                "sensitive_paths": None, "migration_paths": None, "test_paths": None,
                "reason": "invalid_response"}
    added = modified = deleted = malformed = 0
    paths = set()
    for item in data:
        if not isinstance(item, dict):
            malformed += 1
            continue
        old_path, new_path = item.get("old_path"), item.get("new_path")
        if not isinstance(old_path, str) and not isinstance(new_path, str):
            malformed += 1
            continue
        if item.get("deleted_file"):
            deleted += 1
        elif item.get("new_file"):
            added += 1
        else:
            modified += 1
        for path in (old_path, new_path):
            if isinstance(path, str) and path:
                paths.add(path)
    total = added + modified + deleted
    return {
        "state": "partial" if malformed else ("empty" if total == 0 else "available"),
        "total_files": total, "added": added, "modified": modified, "deleted": deleted,
        "sensitive_paths": policy.sensitive_paths(paths),
        "migration_paths": policy.migration_paths(paths),
        "test_paths": policy.test_paths(paths),
        "reason": "malformed_entries" if malformed else None,
    }


def parse_pipeline(mr):
    """Latest pipeline status as GitLab reports it on the MR."""
    pipeline, malformed = None, False
    for key in ("head_pipeline", "pipeline"):
        if key in mr:
            value = mr[key]
            if isinstance(value, dict):
                pipeline = value
                break
            if value is not None:
                malformed = True
    if pipeline is None:
        if malformed:
            return {"status": "unknown", "raw_status": None, "id": None, "url": None,
                    "reason": "invalid_response"}
        return {"status": "no_pipeline", "raw_status": None, "id": None, "url": None, "reason": None}
    raw = _str_or_none(pipeline.get("status"))
    status = _PIPELINE_STATUS.get(raw, "unknown") if raw else "unknown"
    return {
        "status": status, "raw_status": raw,
        "id": _int_or_none(pipeline.get("id")),
        "url": _str_or_none(pipeline.get("web_url")),
        "reason": None if status != "unknown" else ("missing_status" if raw is None else "unrecognized_status"),
    }


def parse_mergeability(mr):
    """Conflict and mergeability metadata; None means GitLab did not establish the answer."""
    has_conflicts = mr.get("has_conflicts")
    if not isinstance(has_conflicts, bool):
        has_conflicts = None
    merge_status = _str_or_none(mr.get("merge_status"))
    detailed = _str_or_none(mr.get("detailed_merge_status"))
    pending = detailed in _PENDING_MERGE_CHECKS or merge_status in _PENDING_MERGE_CHECKS
    if has_conflicts is True or detailed == "conflict" or merge_status in _CONFLICT_MERGE_STATUS:
        conflicts = True
    elif (has_conflicts is False or detailed in _DETAILED_MERGEABLE
          or merge_status in _MERGEABLE_MERGE_STATUS):
        conflicts = False
    else:
        conflicts = None
    if pending:
        state = "partial"
    elif conflicts is not None:
        state = "available"
    elif merge_status or detailed:
        state = "partial"
    else:
        state = "unknown"
    return {
        "state": state, "merge_status": merge_status, "detailed_merge_status": detailed,
        "has_conflicts": has_conflicts, "conflicts": conflicts,
        "rebase_required": detailed == "need_rebase", "pending_check": pending,
    }


def _get_all_complete(path):
    """Read a list endpoint page by page, reporting rather than hiding incomplete pagination."""
    items, page = [], 1
    while page and page <= gitlab.MAX_PAGES:
        current = page
        data, headers = gitlab.get(path, per_page=100, page=page)
        if not isinstance(data, list):
            raise ValueError("GitLab returned an invalid page")
        items.extend(data)
        next_page = headers.get("X-Next-Page") if hasattr(headers, "get") else None
        if next_page in (None, ""):
            return items, None
        try:
            page = int(next_page)
        except (TypeError, ValueError):
            return items, "invalid_pagination"
        if page < 0 or (page and page <= current):
            return items, "invalid_pagination"
    if page:
        return items, "truncated_pagination"
    return items, None


def _fetch_approvals(path):
    try:
        data, _ = gitlab.get(f"{path}/approvals")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return _approvals("not_configured", "http_404")
        return _approvals("unavailable", _failure_reason(exc))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return _approvals("unavailable", _failure_reason(exc))
    return parse_approvals(data)


def _fetch_discussions(path):
    try:
        data, incomplete = _get_all_complete(f"{path}/discussions")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"state": "unavailable", "total": None, "unresolved": None, "all_resolved": None,
                "reason": _failure_reason(exc)}
    if incomplete:
        return {"state": "partial" if incomplete == "truncated_pagination" else "unavailable",
                "total": None, "unresolved": None, "all_resolved": None, "reason": incomplete}
    return parse_discussions(data)


def _fetch_changes(path):
    try:
        data, incomplete = _get_all_complete(f"{path}/diffs")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"state": "unavailable", "total_files": None, "added": None, "modified": None, "deleted": None,
                "sensitive_paths": None, "migration_paths": None, "test_paths": None,
                "reason": _failure_reason(exc)}
    if incomplete:
        return {"state": "partial" if incomplete == "truncated_pagination" else "unavailable",
                "total_files": None, "added": None, "modified": None, "deleted": None,
                "sensitive_paths": None, "migration_paths": None, "test_paths": None, "reason": incomplete}
    return parse_changes(data)


def evaluate(project, iid, mr, pipeline, mergeability, approvals, discussions, changes):
    """Build the structured readiness report from already-fetched, normalized inputs."""
    state = mr["state"]
    draft = mr.get("draft")
    if not isinstance(draft, bool) and isinstance(mr.get("work_in_progress"), bool):
        draft = mr["work_in_progress"]
    if not isinstance(draft, bool):
        draft = None

    warnings = []
    if draft is None:
        warnings.append(_issue("draft_status_unknown", "GitLab did not report whether the merge request is a draft."))

    # Pipeline evidence.
    pipeline_status = pipeline["status"]
    pipeline_evidence = {"status": pipeline_status, "raw_status": pipeline.get("raw_status")}
    if pipeline_status == "failed":
        pipeline_blocker = _issue("pipeline_failed", "The latest pipeline failed.", **pipeline_evidence)
    elif pipeline_status == "canceled":
        pipeline_blocker = _issue("pipeline_canceled", "The latest pipeline was canceled.", **pipeline_evidence)
    elif pipeline_status == "running":
        pipeline_blocker = _issue("pipeline_running", "The latest pipeline is still running.", **pipeline_evidence)
    elif pipeline_status == "pending":
        pipeline_blocker = _issue("pipeline_pending", "The latest pipeline is pending.", **pipeline_evidence)
    else:
        pipeline_blocker = None
    if pipeline_status == "no_pipeline":
        warnings.append(_issue("pipeline_missing", "No pipeline is reported for the merge request.", **pipeline_evidence))
    elif pipeline_status == "unknown":
        warnings.append(_issue("pipeline_unknown", "The latest pipeline status is unavailable or unrecognized.",
                               **pipeline_evidence))
    elif pipeline_status in ("skipped", "manual"):
        warnings.append(_issue("pipeline_not_passed", f"The latest pipeline is {pipeline_status}, not passed.",
                               **pipeline_evidence))

    # Mergeability evidence.
    conflicts = mergeability["conflicts"]
    detailed = mergeability["detailed_merge_status"]
    if mergeability["pending_check"]:
        warnings.append(_issue("mergeability_checking", "GitLab is still checking mergeability.",
                               detailed_merge_status=detailed, merge_status=mergeability["merge_status"]))
    elif mergeability["state"] == "unknown":
        warnings.append(_issue("mergeability_unknown", "GitLab did not report mergeability information."))
    elif conflicts is None:
        warnings.append(_issue("conflicts_unknown", "GitLab did not report whether the merge request has conflicts.",
                               detailed_merge_status=detailed, merge_status=mergeability["merge_status"]))

    # Approval evidence.
    approval_blocker = None
    if approvals["state"] == "available":
        if approvals["satisfied"] is False:
            approval_blocker = _issue("approvals_insufficient", "Required approvals have not been received.",
                                      received=approvals["received"], required=approvals["required"])
    elif approvals["state"] == "not_configured":
        warnings.append(_issue("approvals_not_configured",
                               "The approvals endpoint is not available; approval status is unknown.",
                               reason=approvals["reason"]))
    elif approvals["state"] == "partial":
        warnings.append(_issue("approvals_partial", "GitLab returned incomplete approval information.",
                               reason=approvals["reason"]))
    else:
        warnings.append(_issue("approvals_unavailable", "Approval information could not be retrieved.",
                               reason=approvals["reason"]))

    # Discussion evidence.
    discussion_blocker = None
    if discussions["state"] == "available":
        if discussions["unresolved"] > 0:
            discussion_blocker = _issue("unresolved_discussions", "Some review discussions are unresolved.",
                                        unresolved=discussions["unresolved"], total=discussions["total"])
    elif discussions["state"] == "partial":
        warnings.append(_issue("discussions_partial", "GitLab returned incomplete discussion information.",
                               reason=discussions["reason"]))
    else:
        warnings.append(_issue("discussions_unavailable", "Discussion information could not be retrieved.",
                               reason=discussions["reason"]))

    # Change-summary evidence (does not claim tests are missing when they cannot be established).
    if changes["state"] == "partial":
        warnings.append(_issue("changes_partial", "Changed-file information is incomplete.", reason=changes["reason"]))
    elif changes["state"] == "unavailable":
        warnings.append(_issue("changes_unavailable", "Changed-file information could not be retrieved.",
                               reason=changes["reason"]))

    review_blockers = []
    if state != "opened":
        review_blockers.append(_issue("mr_not_open", f"The merge request state is {state}, not opened.", state=state))
    if draft is True:
        review_blockers.append(_issue("draft_mr", "The merge request is a draft.", draft=True))

    merge_blockers = list(review_blockers)
    if conflicts is True:
        merge_blockers.append(_issue("merge_conflicts", "GitLab reports merge conflicts.", conflicts=True,
                                     detailed_merge_status=detailed))
    if pipeline_blocker:
        merge_blockers.append(pipeline_blocker)
    if approval_blocker:
        merge_blockers.append(approval_blocker)
    if discussion_blocker:
        merge_blockers.append(discussion_blocker)

    # GitLab may know a blocking reason (e.g. requested changes, rebase required, broken status) that
    # no other signal covers. Never report ready while GitLab says the MR is not mergeable.
    if detailed and detailed not in ("mergeable", *_PENDING_MERGE_CHECKS) and not merge_blockers:
        merge_blockers.append(_issue("mergeability_blocked",
                                     f"GitLab reports detailed_merge_status={detailed!r}.",
                                     detailed_merge_status=detailed))

    review = {"status": "ready", "reasons": []}
    if review_blockers:
        review = {"status": "not_ready", "reasons": review_blockers}
    elif draft is None:
        review = {"status": "unknown", "reasons": [w for w in warnings if w["code"] == "draft_status_unknown"]}

    if merge_blockers:
        merge = {"status": "not_ready", "reasons": merge_blockers}
    elif warnings:
        merge = {"status": "unknown", "reasons": warnings}
    else:
        merge = {"status": "ready", "reasons": []}

    sources = {
        "merge_request": "available" if draft is not None else "partial",
        "pipeline": pipeline_status,
        "mergeability": mergeability["state"],
        "approvals": approvals["state"],
        "discussions": discussions["state"],
        "changes": changes["state"],
    }
    complete = {
        "merge_request": {"available"},
        "pipeline": _KNOWN_PIPELINE | {"no_pipeline"},
        "mergeability": {"available"},
        "approvals": {"available"},
        "discussions": {"available"},
        "changes": {"available", "empty"},
    }
    incomplete = [name for name, value in sources.items() if value not in complete[name]]
    data_completeness = {
        "state": "complete" if not incomplete else "partial",
        "complete": not incomplete,
        "sources": sources,
        "incomplete_sources": incomplete,
    }

    return {
        "merge_request": {
            "ref": f"{project}!{iid}", "project": project, "iid": iid,
            "title": _str_or_none(mr.get("title")), "state": state, "draft": draft,
            "url": _str_or_none(mr.get("web_url")),
            "source_branch": _str_or_none(mr.get("source_branch")),
            "target_branch": _str_or_none(mr.get("target_branch")),
        },
        "review_readiness": review,
        "merge_readiness": merge,
        "pipeline": pipeline,
        "mergeability": mergeability,
        "approvals": approvals,
        "discussions": discussions,
        "changes": changes,
        "blockers": merge_blockers,
        "warnings": warnings,
        "data_completeness": data_completeness,
    }


def analyze(project, iid, allowed):
    """Read one MR and its supporting endpoints, then evaluate readiness."""
    path = gitlab.mr_path(project, iid, allowed)
    mr, _ = gitlab.get(path)
    if not isinstance(mr, dict):
        raise ValueError("GitLab returned an invalid merge request response")
    state = mr.get("state")
    if not isinstance(state, str) or not state:
        raise ValueError("GitLab merge request response is missing state")
    return evaluate(
        project, iid, mr, parse_pipeline(mr), parse_mergeability(mr),
        _fetch_approvals(path), _fetch_discussions(path), _fetch_changes(path),
    )
