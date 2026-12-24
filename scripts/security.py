"""Agent fixes for open Dependabot and code scanning alerts, one pull request per group of alerts.

plan      read-only app token             choose alert groups and emit the job matrix
evidence  read-only app token             collect the alerts of one group
propose   subscription credential only    agent edits files, second agent reviews
verify    no credentials at all           upgrade, refresh lockfiles, build and test
publish   write token for one repository  open a pull request; runs no project code
list      your own GitHub login           what is open in every registered repository
local     your own GitHub and CLI login   evidence + propose + verify, never publishes

Alerts are private but this repository's logs, summaries and artifacts are public. In CI, print only
repository, kind and outcome. Nothing else leaves a job unless it is about to become a public pull request.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
import agent
from advisories import vulnerable, version_key
from common import OWNER, api, cursor_pages, paginate, public_repo
from patch_policy import SOURCES, PolicyViolation, Tree, denied, inspect, modules
from repair import FIX_SCHEMA, emit, owners, policy, propose as run_agents, push, repo_path, run_stage

KINDS = ("dependabot", "code-scanning")
BRANCH = "repo-index/security-"
# Dependabot ecosystem -> profiles whose lockfile can prove the fix.
ECOSYSTEMS = {"npm": ("npm", "bun"), "go": ("go",), "pip": ("uv",)}
SEVERITY = {"critical": 0, "high": 1, "medium": 2, "moderate": 2, "low": 3, "error": 4, "warning": 5, "note": 6}
SOURCE_SUFFIXES = tuple({s for suffixes in SOURCES.values() for s in suffixes} | {".java", ".kt"})
PACKAGE = re.compile(r"@?[A-Za-z0-9][\w.~/-]*")
VERSION = re.compile(r"v?\d[\w.+-]*")

def fix_schema(kind):
    # Only a dependency alert can be fixed by refreshing a lockfile.
    outcomes = ["fixed", "refresh-lockfiles", "no-safe-fix"] if kind == "dependabot" else ["fixed", "no-safe-fix"]
    return {**FIX_SCHEMA, "required": [*FIX_SCHEMA["required"], "fixed_alerts"],
            "properties": {**FIX_SCHEMA["properties"], "outcome": {"type": "string", "enum": outcomes},
                           "fixed_alerts": {"type": "array", "items": {"type": "string"}}}}

# --- alerts -----------------------------------------------------------------

def dependency_alert(raw):
    """Trim an alert to validated fields, or None when nothing here could prove a fix."""
    hole, name = raw["security_vulnerability"], raw["dependency"]["package"]["name"]
    patched = (hole.get("first_patched_version") or {}).get("identifier") or ""
    path = raw["dependency"]["manifest_path"].lstrip("/")
    if raw["dependency"]["package"]["ecosystem"] not in ECOSYSTEMS or denied(path) or not PACKAGE.fullmatch(name) or not VERSION.fullmatch(patched):
        return None
    advisory = raw["security_advisory"]
    return {"number": raw["number"], "severity": hole["severity"], "path": path, "package": name,
            "ecosystem": raw["dependency"]["package"]["ecosystem"], "relationship": raw["dependency"].get("relationship"),
            "vulnerable": hole["vulnerable_version_range"], "patched": patched,
            "advisory": advisory["ghsa_id"], "title": advisory["summary"][:300]}

def code_alert(raw):
    instance, rule = raw.get("most_recent_instance") or {}, raw["rule"]
    location = instance.get("location") or {}
    path = location.get("path") or ""
    if not path.endswith(SOURCE_SUFFIXES) or denied(path):
        return None
    return {"number": raw["number"], "severity": rule.get("security_severity_level") or rule.get("severity") or "note",
            "path": path, "start_line": location.get("start_line"), "end_line": location.get("end_line"),
            "tool": raw["tool"]["name"], "rule": rule["id"], "title": (rule.get("description") or "")[:300],
            "message": ((instance.get("message") or {}).get("text") or "")[:2000]}

def covered(alert, pulls, bots):
    """Whether an open dependency-bot pull request already handles this alert."""
    name = re.compile(rf"(?<![\w@/.-]){re.escape(alert['package'])}(?![\w/-])")
    return any(p["user"]["login"] in bots and (alert["advisory"] in (p.get("body") or "") or name.search(p["title"])) for p in pulls)

def fetch(repo, kind):
    return list(cursor_pages(repo_path(repo) + f"/{kind}/alerts", {"state": "open"}))

def rank(alert):
    return SEVERITY.get(alert["severity"], 6), alert["number"]

def groups(repo, kind, pulls, raw):
    """Split alerts into units that one pull request can fix, most severe first."""
    config = policy()
    found = {}
    for item in raw:
        alert = dependency_alert(item) if kind == "dependabot" else code_alert(item)
        if alert is None or kind == "dependabot" and covered(alert, pulls, config["bot_accounts"]):
            continue
        key = (alert["ecosystem"], str(PurePosixPath(alert["path"]).parent)) if kind == "dependabot" else (alert["tool"], alert["rule"])
        found.setdefault(key, []).append(alert)
    result = []
    for alerts in found.values():
        alerts = sorted(alerts, key=rank)[:config["agent"]["limits"]["max_alerts_per_pr"]]
        name = json.dumps([repo, kind, sorted(a["number"] for a in alerts)])
        result.append({"repo": repo, "kind": kind, "id": hashlib.sha256(name.encode()).hexdigest()[:16], "alerts": alerts})
    return sorted(result, key=lambda g: rank(g["alerts"][0]))

def branch(item):
    return f"{BRANCH}{item['kind']}-{item['id']}"

def own_repo(pull, repo):
    return (pull["head"].get("repo") or {}).get("full_name") == f"{OWNER}/{repo}"

def published(item):
    """Whether this exact group already had a pull request, whatever became of it."""
    pulls = api(repo_path(item["repo"]) + "/pulls", {"state": "all", "head": f"{OWNER}:{branch(item)}", "per_page": 1})
    return bool(pulls)

# --- plan -------------------------------------------------------------------

def plan(only_repo=None, only_kind=None, attempted=()):
    """Choose at most one group per repository and kind. Returns (items, notes); both are public."""
    config = policy()
    candidates, notes = [], []
    for repo in [only_repo] if only_repo else config["repositories"]:
        try:
            if not public_repo(api(repo_path(repo))):
                raise ValueError("Not a public owned non-fork repository")
            pulls = [p for p in paginate(repo_path(repo) + "/pulls", {"state": "open"}) if own_repo(p, repo)]
        except (RuntimeError, KeyError) as error:
            notes.append(f"{repo}: UNKNOWN, repository could not be read ({type(error).__name__})")
            continue
        for kind in [only_kind] if only_kind else KINDS:
            if any(p["head"]["ref"].startswith(f"{BRANCH}{kind}-") for p in pulls):
                notes.append(f"{repo} {kind}: waiting for review of an open pull request")
                continue
            try:
                fresh = next((g for g in groups(repo, kind, pulls, fetch(repo, kind)) if g["id"] not in attempted and not published(g)), None)
            except (RuntimeError, KeyError):
                # Never report this as "no alerts": scanning may be off or the app may lack the permission.
                notes.append(f"{repo} {kind}: UNKNOWN, alerts could not be read")
                continue
            if fresh:
                candidates.append(fresh)
            else:
                notes.append(f"{repo} {kind}: nothing to attempt")
    candidates.sort(key=lambda g: rank(g["alerts"][0])[0])
    limit = config["agent"]["limits"]["max_prs_per_run"]
    notes += [f"{g['repo']} {g['kind']}: {'selected' if i < limit else 'run limit reached'}" for i, g in enumerate(candidates)]
    return [{k: g[k] for k in ("repo", "kind", "id")} for g in candidates[:limit]], notes

# --- evidence ---------------------------------------------------------------

def evidence(repo, kind, wanted=None):
    path = repo_path(repo)
    info = api(path)
    if not public_repo(info):
        raise ValueError("Not a public owned non-fork repository")
    pulls = [p for p in paginate(path + "/pulls", {"state": "open"}) if own_repo(p, repo)]
    group = next((g for g in groups(repo, kind, pulls, fetch(repo, kind)) if wanted in (None, g["id"])), None)
    if group is None:
        raise RuntimeError("No matching alerts; they may have changed since planning")
    head = api(path + f"/commits/{info['default_branch']}")["sha"]
    data = {**group, "head": head, "base": head}
    if kind == "code-scanning":
        rule = api(path + f"/code-scanning/alerts/{group['alerts'][0]['number']}")["rule"]
        data["rule_help"] = (rule.get("help") or rule.get("full_description") or "")[:8000]
    return data

# --- propose ----------------------------------------------------------------

def locate(tree, alert):
    """The (profile, directory) whose lockfile covers a dependency alert, or None."""
    for profile, directory in modules(tree.src, [alert["path"]]):
        if profile in ECOSYSTEMS[alert["ecosystem"]]:
            return profile, directory
    return None

def unresolved(tree, alerts):
    """Dependency alerts whose vulnerable version is installed in this checkout."""
    rows = []
    for alert in alerts:
        place = locate(tree, alert)
        if place and vulnerable(place[0], tree.src / place[1], alert["package"], alert["vulnerable"]):
            rows.append((alert, *place))
    return rows

def paths(data):
    return sorted({a["path"] for a in data["alerts"]})

def propose(data, work):
    probe = Tree(Path(work) / "probe").checkout(data["repo"], data["head"])
    if data["kind"] == "dependabot":
        possible = unresolved(probe, data["alerts"])
    else:
        possible = modules(probe.src, paths(data))
    if not possible:
        # No agent call: the alert is stale, or no profile here can build the affected code.
        return {"state": "unsupported", "provider": None, "reviewer": None, "report": None, "review": None, "reason": None}, b""
    result, patch = run_agents(data, Path(work) / "agent", (f"security-{data['kind']}.md", "security-review.md"), fix_schema(data["kind"]))
    if result["state"] == "ready" and data["kind"] == "code-scanning" and not claimed(data, result):
        return {**result, "state": "no-safe-fix"}, b""
    return result, patch

def claimed(data, result):
    known = {str(a["number"]) for a in data["alerts"]}
    return sorted(int(n) for n in known & {n.strip().lstrip("#") for n in result["report"]["fixed_alerts"]})

# --- verify -----------------------------------------------------------------

def upgrade(tree, rows):
    """Move packages the agent left behind to a patched version, using each ecosystem's own tool."""
    wanted = {}
    for alert, profile, directory in rows:
        known = wanted.get((profile, directory, alert["package"]))
        wanted[profile, directory, alert["package"]] = max(filter(None, [known, alert["patched"]]), key=version_key)
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith(("TOKEN", "API_KEY", "SECRET", "PASSWORD"))}
    for (profile, directory, name), patched in wanted.items():
        args = {"go": ["go", "get", f"{name}@v{patched.lstrip('v')}"],
                "npm": ["npm", "update", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund", name],
                "uv": ["uv", "lock", "--upgrade-package", name]}.get(profile)
        if args:
            # A failure is not fatal and its output names the alert: the lockfile check below decides.
            subprocess.run(args, cwd=tree.src / directory, env=env, stdin=subprocess.DEVNULL, capture_output=True)

def normalize(data, result, patch, work):
    """Apply the patch, refresh lockfiles and return (final patch, alert numbers it resolves)."""
    tree = Tree(work).checkout(data["repo"], data["head"])
    alerts, dependency = data["alerts"], data["kind"] == "dependabot"
    before = unresolved(tree, alerts) if dependency else []
    tree.apply(patch)
    if dependency:
        upgrade(tree, unresolved(tree, alerts))
    run_stage(data["repo"], tree, owners(tree, paths(data)), "normalize")
    if dependency:
        left = {a["number"] for a, *_ in unresolved(tree, alerts)}
        # Trust the lockfile, not the agent, about what is fixed.
        resolved = sorted({a["number"] for a, *_ in before} - left)
    else:
        resolved = claimed(data, result)
    if not inspect(tree, policy()["agent"]["limits"], data["head"]) or not resolved:
        raise RuntimeError("The patch resolves none of the alerts")
    return tree.patch(), resolved

# --- publish ----------------------------------------------------------------

def pull_text(data, result, resolved):
    alerts = [a for a in data["alerts"] if a["number"] in resolved]
    report, review = result["report"], result.get("review")
    if data["kind"] == "dependabot":
        names = sorted({a["package"] for a in alerts})
        title = "fix(deps): resolve security alerts in " + (", ".join(names) if len(names) < 4 else f"{len(names)} packages")
        proof = "The refreshed lockfile no longer contains a version in the vulnerable range of these alerts."
        row = lambda a: f"{agent.plain(a['package'], 100)} {agent.plain(a['patched'], 40)} or later, {a['advisory']}"
    else:
        title = f"fix: address code scanning finding {agent.plain(alerts[0]['rule'], 80)}"
        proof = "The scanner was not rerun here. Check that code scanning on this pull request reports the alerts as fixed."
        row = lambda a: f"{agent.plain(a['rule'], 100)} in {agent.plain(a['path'], 200)}"
    lines = [agent.plain(report["summary"], 900), "", "### Alerts", ""]
    lines += [f"- [{a['number']}](https://github.com/{OWNER}/{data['repo']}/security/{data['kind']}/{a['number']}): {row(a)}" for a in alerts]
    lines += ["", proof, ""]
    if report["human_action"].strip():
        lines += [f"**For a human:** {agent.plain(report['human_action'], 600)}", ""]
    if review:
        lines += [f"**Review:** {review['verdict']}, {review['risk']} risk", ""] + [f"- {agent.plain(f, 300)}" for f in review["findings"][:8]] + [""]
    authors = f"Written by {result['provider']}" + (f", reviewed by {result['reviewer']}" if result.get("reviewer") else "")
    lines += ["The build and test commands in the repo-index policy passed in an isolated runner. This repository's own CI and a human review decide the merge.", "",
              f"_{authors}, run by [repo-index](https://github.com/{OWNER}/repo-index). Never merges._"]
    return title, "\n".join(lines)

def publish(data, result, patch, resolved, work):
    """Open one pull request from a new branch. Returns its URL, or None if there already was one."""
    path = repo_path(data["repo"])
    info = api(path)
    if not public_repo(info):
        raise ValueError("Not a public owned non-fork repository")
    if published(data):
        return None
    tree = Tree(work).checkout(data["repo"], data["head"])
    tree.apply(patch)
    # The patch came from another job, so check it again.
    if result["state"] != "ready" or not resolved or not inspect(tree, policy()["agent"]["limits"], data["head"]):
        raise RuntimeError("Nothing verified to publish")
    title, body = pull_text(data, result, resolved)
    name = branch(data)
    if api(path + f"/git/ref/heads/{name}", missing_ok=True):
        raise RuntimeError(f"Branch {name} is left over from an interrupted run; delete it to retry")
    api(path + "/git/refs", data={"ref": f"refs/heads/{name}", "sha": data["head"]})
    push(data["repo"], name, data["head"], tree, result["provider"], title)
    return api(path + "/pulls", data={"title": title, "body": body, "head": name, "base": info["default_branch"]})["html_url"]

# --- command line -----------------------------------------------------------

def summarize(lines):
    print("\n".join(lines))
    if target := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(target, "a", encoding="utf-8") as output:
            output.write("".join(f"- {line}\n" for line in lines))

def private_only():
    if os.getenv("GITHUB_ACTIONS"):
        raise RuntimeError("This prints alert details; run it on your own machine")

def overview():
    """Full counts for the owner. Returns 1 if anything could not be read."""
    private_only()
    failed = 0
    print(f"{'repository':<26}{'kind':<16}{'open':>5}{'for agent':>11}")
    for repo in policy()["repositories"]:
        for kind in KINDS:
            try:
                raw = fetch(repo, kind)
                pulls = list(paginate(repo_path(repo) + "/pulls", {"state": "open"}))
                counts = f"{len(raw):>5}{sum(len(g['alerts']) for g in groups(repo, kind, pulls, raw)):>11}"
            except (RuntimeError, KeyError) as error:
                failed, counts = 1, f"  unknown: {error}"
            print(f"{repo:<26}{kind:<16}{counts}")
    return failed

def save(directory, data, result, patch):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result.json").write_text(json.dumps({"data": data, "result": result}, indent=2, ensure_ascii=False), encoding="utf-8")
    (directory / "fix.patch").write_bytes(patch)

def local(options):
    private_only()
    os.environ[agent.LOCAL_LOGIN] = "1"
    data = evidence(options.repo, options.kind, options.id)
    with tempfile.TemporaryDirectory() as directory:
        result, patch = propose(data, Path(directory) / "propose")
        if result["state"] == "ready" and options.verify:
            print("Verifying: this runs the repository's code on your machine.", file=sys.stderr)
            work = Path(directory) / "verify"
            patch, resolved = normalize(data, result, patch, work)
            result["resolved"] = resolved
            run_stage(data["repo"], Tree(work), owners(Tree(work), paths(data)), "verify")
    save(options.out, data, result, patch)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Saved to {options.out}; nothing was pushed.")

def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stages = parser.add_subparsers(dest="stage", required=True)
    stages.add_parser("list")
    item = stages.add_parser("plan")
    item.add_argument("--repo")
    item.add_argument("--kind", choices=KINDS)
    item.add_argument("--attempted", type=Path, help="file of cache keys that end in an attempted group id")
    for name in ("evidence", "propose", "normalize", "test", "publish", "local"):
        item = stages.add_parser(name)
        item.add_argument("--out", type=Path, required=name != "local", default=Path("repair-output"), help="artifact directory")
        if name in {"evidence", "local"}:
            item.add_argument("--repo", required=True)
            item.add_argument("--kind", choices=KINDS, required=True)
            item.add_argument("--id", required=name == "evidence")
        if name in {"normalize", "test"}:
            item.add_argument("--work", type=Path, required=True)
        if name == "local":
            item.add_argument("--verify", action="store_true", help="also run the build and tests here")
    return parser.parse_args()

def main():
    options = arguments()
    if options.stage == "list":
        return overview()
    if options.stage == "local":
        return local(options)
    if options.stage == "plan":
        attempted = {k.rsplit("-", 1)[1] for k in options.attempted.read_text().split() if "-" in k} if options.attempted else set()
        rows, notes = plan(options.repo or None, options.kind, attempted)
        summarize(notes)
        emit("matrix", json.dumps(rows))
        emit("count", len(rows))
        return 0
    out = options.out
    if options.stage == "evidence":
        out.mkdir(parents=True, exist_ok=True)
        (out / "evidence.json").write_text(json.dumps(evidence(options.repo, options.kind, options.id)), encoding="utf-8")
        return 0
    if options.stage == "propose":
        data = json.loads((out / "evidence.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            result, patch = propose(data, directory)
        save(out, data, result, patch)
        emit("state", result["state"])
        summarize([f"{data['repo']} {data['kind']}: {result['state']}"])
        # A usage limit or outage should be visible and must not count as an attempt.
        return 1 if result["state"] == "agent-unavailable" else 0
    saved = json.loads((out / "result.json").read_text(encoding="utf-8"))
    data, result = saved["data"], saved["result"]
    if options.stage == "normalize":
        patch, resolved = normalize(data, result, (out / "fix.patch").read_bytes(), options.work)
        (out / "verified.patch").write_bytes(patch)
        (out / "resolved.json").write_text(json.dumps(resolved), encoding="utf-8")
    elif options.stage == "test":
        tree = Tree(options.work)
        run_stage(data["repo"], tree, owners(tree, paths(data)), "verify")
    elif options.stage == "publish":
        with tempfile.TemporaryDirectory() as directory:
            url = publish(data, result, (out / "verified.patch").read_bytes(), json.loads((out / "resolved.json").read_text()), directory)
        summarize([f"{data['repo']} {data['kind']}: {url or 'a pull request already exists'}"])
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PolicyViolation as error:
        # The message names the file, which would point at an unfixed alert in a public log.
        raise SystemExit("Patch rejected by policy" if os.getenv("GITHUB_ACTIONS") else f"Patch rejected by policy: {error}") from None
