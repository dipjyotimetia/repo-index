"""Catalogue storage and public GitHub API access; standard library only."""
import json
import os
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

def api(path, query=None, missing_ok=False):
    url = "https://api.github.com/" + path.lstrip("/")
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"repo-index"}
    if token := os.getenv("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers),timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if missing_ok and error.code == 404:
            return None
        raise RuntimeError(f"GitHub API {error.code}: {path}") from None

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

def public_repo(repo):
    return (repo.get("owner",{}).get("login","").lower()==OWNER and
            repo.get("private") is False and repo.get("visibility")=="public" and
            repo.get("fork") is False and
            repo.get("name") not in EXCLUDED)

def project_index():
    return {p["repo"]:p for p in load("catalog/projects.yaml")}

def check_catalog():
    projects=load("catalog/projects.yaml")
    taxonomy=load("catalog/taxonomy.yaml")
    seen=set()
    import re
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
    policy=load("catalog/maintenance.yaml")
    if set(policy) != {"repositories","bot_accounts"} or not set(policy["repositories"]) <= set(project_index()):
        raise ValueError("Maintenance allowlist must contain only catalogued repositories")
    return projects,taxonomy
