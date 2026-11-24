"""Read-only GitLab REST client: GET only, one host, per-caller project allow-list, no redirects."""

import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import certifi

GITLAB_URL = os.environ.get("GITLAB_URL", "https://gitlab.com").rstrip("/")
TIMEOUT = 30
MAX_PAGES = 10
RETRIES = 3  # on 429 (rate limit) and 5xx, waiting Retry-After (capped) or 1s, 2s, ...
log = logging.getLogger("docent_mcp.gitlab")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx becomes an HTTPError instead of a request to another host


# Mozilla's current CA list (certifi), so TLS doesn't depend on how old the base image's ca-certificates are.
TLS = ssl.create_default_context(cafile=certifi.where())
_opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=TLS))


def check_project(project, allowed):
    """Return the URL-encoded id of a project the caller may read, or raise."""
    if project not in allowed:
        raise PermissionError(f"project '{project}' is not available to you (allowed: {', '.join(allowed)})")
    return urllib.parse.quote(project, safe="")


def get(path, **query):
    """GET one page. Returns (decoded JSON, response headers)."""
    url = f"{GITLAB_URL}/api/v4/{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query, doseq=True)
    request = urllib.request.Request(url, method="GET", headers={"PRIVATE-TOKEN": os.environ["GITLAB_TOKEN"]})
    for attempt in range(RETRIES + 1):
        try:
            with _opener.open(request, timeout=TIMEOUT) as response:
                return json.load(response), response.headers
        except urllib.error.HTTPError as exc:
            if attempt == RETRIES or (exc.code != 429 and exc.code < 500):
                raise
            time.sleep(min(float(exc.headers.get("Retry-After") or attempt + 1), 10))


def get_all(path, **query):
    """GET every page (up to MAX_PAGES x 100 items)."""
    items, page = [], 1
    while page and page <= MAX_PAGES:
        data, headers = get(path, per_page=100, page=page, **query)
        items.extend(data)
        page = int(headers.get("X-Next-Page") or 0)
    if page:
        log.warning("truncated %s at %d items", path, len(items))
    return items


def project_of(mr):
    """Project path of an MR from an instance-wide listing ("group/repo!3" -> "group/repo")."""
    return mr["references"]["full"].rsplit("!", 1)[0]


def mr_path(project, iid, allowed):
    return f"projects/{check_project(project, allowed)}/merge_requests/{int(iid)}"
