"""Catalogue storage and public GitHub API access; standard library only."""

import http.client
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = "dipjyotimetia"
EXCLUDED = {".github", "dipjyotimetia", "homebrew-tap", "screenshots", "repo-index"}
MATURITY = {"active", "maintained", "research", "experimental", "specification", "earlier", "unreviewed", "archived"}


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def write(path, value):
    target = ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


class CatalogError(ValueError):
    """A mistake in the catalogue or a command argument; the message says how to correct it."""


class GitHubError(RuntimeError):
    """A failed GitHub API call. `code` is the HTTP status, or None if there was no answer."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def why(error):
    """A short cause that is safe to publish: it names no path, alert or file."""
    if isinstance(error, GitHubError):
        return f"GitHub API {error.code}" if error.code else "GitHub API unreachable"
    return type(error).__name__


def run(main, private=False):
    """Run a script. Expected errors print one line; anything else is a bug and keeps its traceback."""
    try:
        raise SystemExit(main())
    except (CatalogError, GitHubError) as error:
        text = why(error) if private and isinstance(error, GitHubError) else str(error)
        raise SystemExit(("::error::" if os.getenv("GITHUB_ACTIONS") else "Error: ") + text) from None


def summary(text):
    """Add Markdown to the run page in GitHub Actions; does nothing elsewhere."""
    if target := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(target, "a", encoding="utf-8") as output:
            output.write(text)


def table(header, rows):
    """A Markdown table, followed by a blank line."""
    line = lambda cells: "| " + " | ".join(" ".join(str(c).split()).replace("|", "\\|") for c in cells) + " |\n"
    return line(header) + line(["---"] * len(header)) + "".join(map(line, rows)) + "\n"


def pull_link(repo, number):
    return f"[#{number}](https://github.com/{OWNER}/{repo}/pull/{number})"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Surface redirects so credentials are never forwarded to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
RETRY_STATUS = {429, 500, 502, 503, 504}
ATTEMPTS = 4
MAX_WAIT = 90


def _retry_wait(error, attempt):
    """Seconds to wait before retrying an HTTP error, or None when it is final."""
    headers = error.headers or {}
    limited = error.code in {403, 429} and (headers.get("Retry-After") or headers.get("X-RateLimit-Remaining") == "0")
    if limited:
        wait = headers.get("Retry-After") or float(headers.get("X-RateLimit-Reset") or 0) - time.time()
        wait = max(1.0, float(wait))
        return wait if wait <= MAX_WAIT else None
    return 2.0**attempt if error.code in RETRY_STATUS else None


def _cause(error, certificate=False):
    """Why a connection failed. Other messages are left out, because one could quote the credential."""
    if certificate:
        return (
            "Python does not trust the server certificate; on macOS run 'Install Certificates.command' "
            "from the Python folder, or set SSL_CERT_FILE=/etc/ssl/cert.pem"
        )
    return (
        f"{type(error).__name__}: {error.reason}" if isinstance(error, urllib.error.URLError) else type(error).__name__
    )


def _request(path, query=None, data=None, method=None):
    url = "https://api.github.com/" + path.lstrip("/")
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "repo-index",
    }
    if token := os.getenv("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    body = None if data is None else json.dumps(data).encode()
    return urllib.request.Request(url, data=body, headers=headers, method=method)


def api(path, query=None, missing_ok=False, data=None, method=None):
    """Call the GitHub API. Reads retry transient failures; writes are sent once."""
    return _call(path, query, missing_ok, data, method)[0]


def _call(path, query=None, missing_ok=False, data=None, method=None):
    """Return (JSON body, Link header)."""
    reading = data is None and method is None
    attempts = ATTEMPTS if reading else 1
    for attempt in range(attempts):
        try:
            with _OPENER.open(_request(path, query, data, method), timeout=30) as response:
                body = response.read()
                return json.loads(body) if body else None, getattr(response, "headers", {}).get("Link") or ""
        except urllib.error.HTTPError as error:
            if missing_ok and error.code == 404:
                return None, ""
            if error.code in {301, 307, 308} and reading:
                raise GitHubError(
                    f"GitHub API moved: {path} (renamed or transferred repository?)", error.code
                ) from None
            wait = _retry_wait(error, attempt)
            if wait is None or attempt == attempts - 1:
                raise GitHubError(f"GitHub API {error.code}: {path}", error.code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, ValueError) as error:
            # ValueError and HTTPException: the response was cut off before the JSON ended.
            wait = 2.0**attempt
            certificate = isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError)
            if certificate or attempt == attempts - 1:
                raise GitHubError(f"GitHub API unreachable: {path} ({_cause(error, certificate)})") from None
        time.sleep(wait)


def download_log(path, limit):
    """Return the tail of a redirected text download, or None if it is unavailable.

    The signed storage URL is fetched without the GitHub credential.
    """
    try:
        _OPENER.open(_request(path), timeout=30).close()
        return None
    except urllib.error.HTTPError as error:
        location = error.headers.get("Location") if error.code in {301, 302, 307} else None
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return None
    if not location or urllib.parse.urlparse(location).scheme != "https":
        return None
    try:
        with urllib.request.urlopen(location, timeout=60) as response:
            tail = b""
            while chunk := response.read(1 << 16):
                tail = (tail + chunk)[-limit:]
            return tail.decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
        return None


def paginate(path, query=None):
    page = 1
    while True:
        batch = api(path, {**(query or {}), "page": page, "per_page": 100})
        if not isinstance(batch, list):
            raise ValueError("Expected a paginated list")
        yield from batch
        if len(batch) < 100:
            return
        page += 1


def cursor_pages(path, query=None):
    """List an endpoint that rejects page numbers, such as Dependabot alerts."""
    query = {**(query or {}), "per_page": 100}
    while True:
        batch, link = _call(path, query)
        yield from batch
        following = re.search(r'<([^>]+)>;\s*rel="next"', link)
        if not following:
            return
        # Take only the cursor, so the credential is never sent to a URL from a response.
        cursor = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(following[1]).query)).get("after")
        if not cursor or cursor == query.get("after"):
            raise ValueError("Expected a new pagination cursor")
        query["after"] = cursor


def public_repo(repo):
    return (
        repo.get("owner", {}).get("login", "").lower() == OWNER
        and repo.get("private") is False
        and repo.get("visibility") == "public"
        and repo.get("fork") is False
        and repo.get("name") not in EXCLUDED
    )


def project_index():
    return {p["repo"]: p for p in load("catalog/projects.json")}


PROJECT_FIELDS = {"repo", "category", "maturity", "featured", "summary", "technologies", "docs"}


def check_project(p, taxonomy, label):
    """Raise CatalogError naming the project and field that need attention."""

    def need(ok, field, rule):
        if not ok:
            raise CatalogError(f"catalog/projects.json, {label}: '{field}' {rule}")

    for field in sorted(PROJECT_FIELDS - set(p)):
        need(False, field, "is missing")
    for field in sorted(set(p) - PROJECT_FIELDS):
        need(False, field, "is not a known field")
    need(
        isinstance(p["repo"], str) and re.fullmatch(r"[A-Za-z0-9_.-]+", p["repo"]) and p["repo"] not in EXCLUDED,
        "repo",
        "is not a repository that can be listed",
    )
    need(p["category"] in taxonomy, "category", "must be one of " + ", ".join(taxonomy))
    need(p["maturity"] in MATURITY, "maturity", "must be one of " + ", ".join(sorted(MATURITY)))
    need(type(p["featured"]) is bool, "featured", "must be true or false")
    need(isinstance(p["summary"], str) and p["summary"].strip(), "summary", "must not be empty")
    need(
        isinstance(p["technologies"], list) and all(isinstance(t, str) and t.strip() for t in p["technologies"]),
        "technologies",
        "must be a list of names",
    )
    if p["docs"] is not None:
        u = urllib.parse.urlparse(p["docs"])
        need(
            u.scheme == "https" and u.hostname and not u.username and not u.password,
            "docs",
            "must be an https address or null",
        )
    need(not (p["featured"] and p["maturity"] == "unreviewed"), "featured", "cannot be true for an unreviewed project")


def check_catalog():
    projects = load("catalog/projects.json")
    taxonomy = load("catalog/taxonomy.json")
    seen = set()
    for position, p in enumerate(projects, 1):
        label = str(p.get("repo") or f"entry {position}")
        check_project(p, taxonomy, label)
        if label.lower() in seen:
            raise CatalogError(f"catalog/projects.json lists {label} twice")
        seen.add(label.lower())
    check_policy(load("catalog/maintenance.json"), {p["repo"] for p in projects})
    return projects, taxonomy


def load_snapshot(projects):
    """Public metadata of exactly the catalogued repositories."""
    snapshot = load("catalog/snapshot.json")
    names, known = {p["repo"] for p in projects}, set(snapshot["repositories"])
    if names != known:
        parts = [
            f"{text} {', '.join(sorted(found))}"
            for text, found in (("has no data for", names - known), ("still lists", known - names))
            if found
        ]
        raise CatalogError(f"catalog/snapshot.json {' and '.join(parts)}; run python scripts/discover.py")
    return snapshot


POLICY_FIELDS = {"repositories", "bot_accounts", "agent"}
LIMITS = {
    "max_prs_per_run",
    "max_attempts_per_pr",
    "max_turns",
    "agent_timeout_minutes",
    "max_changed_files",
    "max_changed_lines",
    "max_alerts_per_pr",
}


def check_policy(policy, catalogued):
    if set(policy) != POLICY_FIELDS:
        raise CatalogError("catalog/maintenance.json must contain exactly: " + ", ".join(sorted(POLICY_FIELDS)))
    if unknown := set(policy["repositories"]) - catalogued:
        raise CatalogError(
            "catalog/maintenance.json lists repositories that are not in catalog/projects.json: "
            + ", ".join(sorted(unknown))
        )
    agent = policy["agent"]
    if set(agent) != {"providers", "limits", "verify"}:
        raise CatalogError("Unexpected agent policy fields")
    if (
        not agent["providers"]
        or not set(agent["providers"]) <= {"claude", "codex"}
        or len(set(agent["providers"])) != len(agent["providers"])
    ):
        raise CatalogError("Agent providers must be a non-empty ordering of claude and codex")
    if set(agent["limits"]) != LIMITS or any(type(v) is not int or v < 1 for v in agent["limits"].values()):
        raise CatalogError("Agent limits must be positive integers")
    if not set(agent["verify"]) <= set(policy["repositories"]):
        raise CatalogError("Verify overrides must name allowlisted repositories")
    for overrides in agent["verify"].values():
        if any(not re.fullmatch(r"(go|npm|bun|uv|gradle):[\w./-]+", key) for key in overrides):
            raise CatalogError("Verify override keys must be profile:directory")
        if any(not cmds or any(not isinstance(c, str) or not c.strip() for c in cmds) for cmds in overrides.values()):
            raise CatalogError("Verify overrides must be non-empty command lists")
