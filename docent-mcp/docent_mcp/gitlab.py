"""Read-only GitLab REST client: GET only, one host, per-caller project allow-list, no redirects."""

import json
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


class IncompletePaginationError(RuntimeError):
    """GitLab had more pages than the client is allowed to fetch in one call."""

    def __init__(self, path, fetched, next_page=None):
        self.path = path
        self.fetched = fetched
        self.next_page = next_page
        super().__init__(f"incomplete GitLab listing for {path}: {fetched} items fetched, more pages exist")


def _pages(path, stop=None, **query):
    """Fetch pages newest-first until `stop(item)` matches or GitLab has no more pages.

    Raises IncompletePaginationError when MAX_PAGES is reached with pages still left and `stop` didn't
    match: silently returning a prefix would make the caller treat partial data as complete.
    """
    items, page = [], 1
    while page and page <= MAX_PAGES:
        data, headers = get(path, per_page=100, page=page, **query)
        items.extend(data)
        if stop is not None and any(stop(item) for item in data):
            return items
        page = int(headers.get("X-Next-Page") or 0)
    if page:
        raise IncompletePaginationError(path, len(items), page)
    return items


def get_all(path, **query):
    """GET every page, or raise IncompletePaginationError instead of returning a partial listing."""
    return _pages(path, **query)


def get_recent(path, stop, **query):
    """GET newest-first pages until `stop(item)` matches on a page, or raise if that needs too many pages.

    The caller's query must sort newest-first; items at/after the stop boundary may be included for the caller
    to filter. This reads only the pages needed for the requested time window.
    """
    return _pages(path, stop=stop, **query)


def project_of(mr):
    """Project path of an MR from an instance-wide listing ("group/repo!3" -> "group/repo")."""
    return mr["references"]["full"].rsplit("!", 1)[0]


def mr_path(project, iid, allowed):
    return f"projects/{check_project(project, allowed)}/merge_requests/{int(iid)}"
