"""Catalogue storage and public GitHub API access; standard library only."""
import http.client
import json
import os
import re
import ssl
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = "dipjyotimetia"
EXCLUDED = {".github", "dipjyotimetia", "homebrew-tap", "screenshots", "repo-index"}
MATURITY = {"active","maintained","research","experimental","specification","earlier","unreviewed","archived"}

def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))

def write(path, value):
    target = ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)+"\n", encoding="utf-8")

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
    return 2.0 ** attempt if error.code in RETRY_STATUS else None

def _cause(error, certificate=False):
    """Why a connection failed. Other messages are left out, because one could quote the credential."""
    if certificate:
        return ("Python does not trust the server certificate; on macOS run 'Install Certificates.command' "
                "from the Python folder, or set SSL_CERT_FILE=/etc/ssl/cert.pem")
    return f"{type(error).__name__}: {error.reason}" if isinstance(error, urllib.error.URLError) else type(error).__name__

def _request(path, query=None, data=None, method=None):
    url = "https://api.github.com/" + path.lstrip("/")
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"repo-index"}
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
                raise RuntimeError(f"GitHub API moved: {path} (renamed or transferred repository?)") from None
            wait = _retry_wait(error, attempt)
            if wait is None or attempt == attempts - 1:
                raise RuntimeError(f"GitHub API {error.code}: {path}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, ValueError) as error:
            # ValueError and HTTPException: the response was cut off before the JSON ended.
            wait = 2.0 ** attempt
            certificate = isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError)
            if certificate or attempt == attempts - 1:
                raise RuntimeError(f"GitHub API unreachable: {path} ({_cause(error, certificate)})") from None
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
    page=1
    while True:
        batch=api(path,{**(query or {}),"page":page,"per_page":100})
        if not isinstance(batch,list):
            raise ValueError("Expected a paginated list")
        yield from batch
        if len(batch)<100:
            return
        page += 1

def cursor_pages(path, query=None):
    """List an endpoint that rejects page numbers, such as Dependabot alerts."""
    query={**(query or {}),"per_page":100}
    while True:
        batch,link=_call(path,query)
        yield from batch
        following=re.search(r'<([^>]+)>;\s*rel="next"',link)
        if not following:
            return
        # Take only the cursor, so the credential is never sent to a URL from a response.
        cursor=dict(urllib.parse.parse_qsl(urllib.parse.urlparse(following[1]).query)).get("after")
        if not cursor or cursor==query.get("after"):
            raise ValueError("Expected a new pagination cursor")
        query["after"]=cursor

def public_repo(repo):
    return (repo.get("owner",{}).get("login","").lower()==OWNER and
            repo.get("private") is False and repo.get("visibility")=="public" and
            repo.get("fork") is False and
            repo.get("name") not in EXCLUDED)

def project_index():
    return {p["repo"]:p for p in load("catalog/projects.json")}

def check_catalog():
    projects=load("catalog/projects.json")
    taxonomy=load("catalog/taxonomy.json")
    seen=set()
    for p in projects:
        if set(p)!={"repo","category","maturity","featured","summary","technologies","docs"}:
            raise ValueError("Unexpected project fields")
        n=p["repo"]
        if not isinstance(n,str) or not re.fullmatch(r"[A-Za-z0-9_.-]+",n) or n in EXCLUDED or n.lower() in seen:
            raise ValueError(f"Invalid or duplicate repository: {n}")
        seen.add(n.lower())
        if p["category"] not in taxonomy or p["maturity"] not in MATURITY:
            raise ValueError(f"Invalid taxonomy: {n}")
        if type(p["featured"]) is not bool or not isinstance(p["summary"],str) or not p["summary"].strip():
            raise ValueError(f"Invalid editorial fields: {n}")
        if not isinstance(p["technologies"],list) or any(not isinstance(t,str) or not t.strip() for t in p["technologies"]):
            raise ValueError(f"Invalid technologies: {n}")
        if p["docs"] is not None:
            u=urllib.parse.urlparse(p["docs"])
            if u.scheme!="https" or not u.hostname or u.username or u.password:
                raise ValueError(f"Invalid docs URL: {n}")
    check_policy(load("catalog/maintenance.json"), {p["repo"] for p in projects})
    return projects,taxonomy

POLICY_FIELDS={"repositories","bot_accounts","agent"}
LIMITS={"max_prs_per_run","max_attempts_per_pr","max_turns","agent_timeout_minutes","max_changed_files","max_changed_lines","max_alerts_per_pr"}

def check_policy(policy, catalogued):
    if set(policy)!=POLICY_FIELDS or not set(policy["repositories"])<=catalogued:
        raise ValueError("Maintenance allowlist must contain only catalogued repositories")
    agent=policy["agent"]
    if set(agent)!={"providers","limits","verify"}:
        raise ValueError("Unexpected agent policy fields")
    if not agent["providers"] or not set(agent["providers"])<={"claude","codex"} or len(set(agent["providers"]))!=len(agent["providers"]):
        raise ValueError("Agent providers must be a non-empty ordering of claude and codex")
    if set(agent["limits"])!=LIMITS or any(type(v) is not int or v<1 for v in agent["limits"].values()):
        raise ValueError("Agent limits must be positive integers")
    if not set(agent["verify"])<=set(policy["repositories"]):
        raise ValueError("Verify overrides must name allowlisted repositories")
    for overrides in agent["verify"].values():
        if any(not re.fullmatch(r"(go|npm|bun|uv|gradle):[\w./-]+",key) for key in overrides):
            raise ValueError("Verify override keys must be profile:directory")
        if any(not cmds or any(not isinstance(c,str) or not c.strip() for c in cmds) for cmds in overrides.values()):
            raise ValueError("Verify overrides must be non-empty command lists")
