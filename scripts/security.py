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
import pipeline
from advisories import version_key, vulnerable
from common import OWNER, api, cursor_pages, paginate, public_repo, run, summary, table, why
from patch_policy import SOURCES, PolicyViolation, Tree, denied, inspect, modules
from pipeline import FIX_SCHEMA, VerificationFailed, emit, owners, policy, push, repo_path, run_stage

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
    return {
        **FIX_SCHEMA,
        "required": [*FIX_SCHEMA["required"], "fixed_alerts"],
        "properties": {
            **FIX_SCHEMA["properties"],
            "outcome": {"type": "string", "enum": outcomes},
            "fixed_alerts": {"type": "array", "items": {"type": "string"}},
        },
    }


# --- alerts -----------------------------------------------------------------


def dependency_alert(raw):
    """Trim an alert to validated fields, or None when nothing here could prove a fix."""
    hole, name = raw["security_vulnerability"], raw["dependency"]["package"]["name"]
    patched = (hole.get("first_patched_version") or {}).get("identifier") or ""
    path = raw["dependency"]["manifest_path"].lstrip("/")
    if (
        raw["dependency"]["package"]["ecosystem"] not in ECOSYSTEMS
        or denied(path)
        or not PACKAGE.fullmatch(name)
        or not VERSION.fullmatch(patched)
    ):
        return None
    advisory = raw["security_advisory"]
    return {
        "number": raw["number"],
        "severity": hole["severity"],
        "path": path,
        "package": name,
        "ecosystem": raw["dependency"]["package"]["ecosystem"],
        "relationship": raw["dependency"].get("relationship"),
        "vulnerable": hole["vulnerable_version_range"],
        "patched": patched,
        "advisory": advisory["ghsa_id"],
        "title": advisory["summary"][:300],
    }


def code_alert(raw):
    instance, rule = raw.get("most_recent_instance") or {}, raw["rule"]
    location = instance.get("location") or {}
    path = location.get("path") or ""
    if not path.endswith(SOURCE_SUFFIXES) or denied(path):
        return None
    return {
        "number": raw["number"],
        "severity": rule.get("security_severity_level") or rule.get("severity") or "note",
        "path": path,
        "start_line": location.get("start_line"),
        "end_line": location.get("end_line"),
        "tool": raw["tool"]["name"],
        "rule": rule["id"],
        "title": (rule.get("description") or "")[:300],
        "message": ((instance.get("message") or {}).get("text") or "")[:2000],
    }


def covered(alert, pulls, bots):
    """Whether an open dependency-bot pull request already handles this alert."""
    name = re.compile(rf"(?<![\w@/.-]){re.escape(alert['package'])}(?![\w/-])")
    return any(
        p["user"]["login"] in bots and (alert["advisory"] in (p.get("body") or "") or name.search(p["title"]))
        for p in pulls
    )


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
        key = (
            (alert["ecosystem"], str(PurePosixPath(alert["path"]).parent))
            if kind == "dependabot"
            else (alert["tool"], alert["rule"])
        )
        found.setdefault(key, []).append(alert)
    result = []
    for members in found.values():
        alerts = sorted(members, key=rank)[: config["agent"]["limits"]["max_alerts_per_pr"]]
        name = json.dumps([repo, kind, sorted(a["number"] for a in alerts)])
        result.append(
            {"repo": repo, "kind": kind, "id": hashlib.sha256(name.encode()).hexdigest()[:16], "alerts": alerts}
        )
    return sorted(result, key=lambda g: rank(g["alerts"][0]))


def branch(item):
    return f"{BRANCH}{item['kind']}-{item['id']}"


def own_repo(pull, repo):
    return (pull["head"].get("repo") or {}).get("full_name") == f"{OWNER}/{repo}"


def published(item):
    """Whether this exact group already had a pull request, whatever became of it."""
    pulls = api(repo_path(item["repo"]) + "/pulls", {"state": "all", "head": f"{OWNER}:{branch(item)}", "per_page": 1})
    return bool(pulls)


def leftover(item):
    """Whether the branch exists although the group has no pull request."""
    return api(repo_path(item["repo"]) + f"/git/ref/heads/{branch(item)}", missing_ok=True) is not None


# --- plan -------------------------------------------------------------------


def unreadable(error):
    """Why alerts could not be read, as far as GitHub's answer tells."""
    hint = {403: "turned off in the repository, or the app lacks permission", 404: "never scanned or not set up"}.get(
        getattr(error, "code", None)
    )
    return f"UNKNOWN, alerts could not be read ({why(error)}{': ' + hint if hint else ''})"


def plan(only_repo=None, only_kind=None, attempted=()):
    """Choose at most one group per repository and kind. Returns (items, notes); both are public.

    A note is (repository, kind or "", result).
    """
    config = policy()
    candidates, notes = [], []
    for repo in [only_repo] if only_repo else config["repositories"]:
        try:
            info = api(repo_path(repo))
            if not public_repo(info):
                raise ValueError("Not a public owned non-fork repository")
            if info.get("archived"):
                notes.append((repo, "", "archived, skipped"))
                continue
            pulls = [p for p in paginate(repo_path(repo) + "/pulls", {"state": "open"}) if own_repo(p, repo)]
        except (RuntimeError, KeyError, ValueError) as error:
            notes.append((repo, "", f"UNKNOWN, repository could not be read ({why(error)})"))
            continue
        for kind in [only_kind] if only_kind else KINDS:
            if any(p["head"]["ref"].startswith(f"{BRANCH}{kind}-") for p in pulls):
                notes.append((repo, kind, "waiting for review of an open pull request"))
                continue
            try:
                waiting = [
                    g
                    for g in groups(repo, kind, pulls, fetch(repo, kind))
                    if g["id"] not in attempted and not published(g)
                ]
                fresh = next((g for g in waiting if not leftover(g)), None)
            except (RuntimeError, KeyError, ValueError) as error:
                # Never report this as "no alerts": scanning may be off or the app may lack the permission.
                notes.append((repo, kind, unreadable(error)))
                continue
            if fresh:
                candidates.append(fresh)
            elif waiting:
                notes.append(
                    (repo, kind, f"blocked by a {BRANCH}{kind} branch without a pull request; delete it to retry")
                )
            else:
                notes.append((repo, kind, "nothing to attempt"))
    candidates.sort(key=lambda g: rank(g["alerts"][0])[0])
    limit = config["agent"]["limits"]["max_prs_per_run"]
    notes += [
        (g["repo"], g["kind"], "selected" if i < limit else "run limit reached") for i, g in enumerate(candidates)
    ]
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
        return {"state": "unsupported", **pipeline.NO_ANSWER}, b""
    result, patch = pipeline.propose(
        data, Path(work) / "agent", (f"security-{data['kind']}.md", "security-review.md"), fix_schema(data["kind"])
    )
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
    env = pipeline.project_env()
    for (profile, directory, name), patched in wanted.items():
        args = {
            "go": ["go", "get", f"{name}@v{patched.lstrip('v')}"],
            "npm": ["npm", "update", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund", name],
            "uv": ["uv", "lock", "--upgrade-package", name],
        }.get(profile)
        if args:
            # A failure is not fatal and its output names the alert: the lockfile check below decides.
            subprocess.run(
                args, cwd=tree.src / directory, env=env, stdin=subprocess.DEVNULL, capture_output=True, check=False
            )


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
        raise VerificationFailed("The patch resolves none of the alerts")
    return tree.patch(), resolved


# --- publish ----------------------------------------------------------------


def pull_text(data, result, resolved):
    alerts = [a for a in data["alerts"] if a["number"] in resolved]
    report, review = result["report"], result.get("review")
    if data["kind"] == "dependabot":
        names = sorted({a["package"] for a in alerts})
        title = "fix(deps): resolve security alerts in " + (
            ", ".join(names) if len(names) < 4 else f"{len(names)} packages"
        )
        proof = "The refreshed lockfile no longer contains a version in the vulnerable range of these alerts."
        row = lambda a: f"{agent.plain(a['package'], 100)} {agent.plain(a['patched'], 40)} or later, {a['advisory']}"
    else:
        title = f"fix: address code scanning finding {agent.plain(alerts[0]['rule'], 80)}"
        proof = (
            "The scanner was not rerun here. Check that code scanning on this pull request reports the alerts as fixed."
        )
        row = lambda a: f"{agent.plain(a['rule'], 100)} in {agent.plain(a['path'], 200)}"
    lines = [agent.plain(report["summary"], 900), "", "### Alerts", ""]
    lines += [
        f"- [{a['number']}](https://github.com/{OWNER}/{data['repo']}/security/{data['kind']}/{a['number']}): {row(a)}"
        for a in alerts
    ]
    lines += ["", proof, ""]
    if report["human_action"].strip():
        lines += [f"**For a human:** {agent.plain(report['human_action'], 600)}", ""]
    lines += pipeline.review_lines(review)
    lines += [
        "The build and test commands in the repo-index policy passed in an isolated runner. This repository's own CI and a human review decide the merge.",
        "",
        pipeline.signature(result),
    ]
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
    if leftover(data):
        raise RuntimeError(f"Branch {name} is left over from an interrupted run; delete it to retry")
    api(path + "/git/refs", data={"ref": f"refs/heads/{name}", "sha": data["head"]})
    try:
        push(data["repo"], name, data["head"], tree, result["provider"], title)
        return api(path + "/pulls", data={"title": title, "body": body, "head": name, "base": info["default_branch"]})[
            "html_url"
        ]
    except RuntimeError:
        # A lost response can hide a pull request that was created, so look before removing our own branch.
        if published(data):
            return f"https://github.com/{OWNER}/{data['repo']}/pulls"
        api(path + f"/git/refs/heads/{name}", method="DELETE")
        raise


# --- command line -----------------------------------------------------------

# What the owner can do about each outcome. The reason itself stays private.
NEXT = {
    "ready": "The fix passed review. Live mode tests it and opens a pull request.",
    "no-safe-fix": "The agent found no safe fix. Fix the alerts by hand or dismiss them.",
    "rejected-by-policy": "The fix broke a patch rule. See which one on your own machine: {local}",
    "rejected-by-review": "The reviewer turned the fix down. See why on your own machine: {local}",
    "unsupported": "The alerts are out of date, or no supported module contains them. Check them by hand.",
    "agent-unavailable": "No agent answered. The next run tries again; run Check agent credentials if this repeats.",
}


def next_step(repo, kind, state):
    return NEXT[state].format(local=f"`python scripts/security.py local --repo {repo} --kind {kind}`")


def summarize(title, rows, header=("Repository", "Alerts", "Result")):
    """Print rows and add them to the run page. Both are public."""
    for row in rows:
        print(": ".join(filter(None, row)))
    summary(f"## {title}\n\n" + table(header, rows))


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
    pipeline.save(options.out, data, result, patch)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Saved to {options.out}; nothing was pushed.")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stages = parser.add_subparsers(dest="stage", required=True)
    stages.add_parser("list")
    parsers = pipeline.add_stages(stages)
    for name in ("plan", "evidence", "local"):
        parsers[name].add_argument("--kind", choices=KINDS, required=name != "plan")
    for name in ("evidence", "local"):
        parsers[name].add_argument("--id", required=name == "evidence")
    return parser.parse_args()


def main():
    options = arguments()
    out = getattr(options, "out", None)
    if options.stage == "list":
        return overview()
    if options.stage == "local":
        local(options)
    elif options.stage == "plan":
        rows, notes = plan(options.repo or None, options.kind, pipeline.attempted_ids(options.attempted))
        summarize(f"Security fix plan ({options.mode})", notes)
        emit("matrix", json.dumps(rows))
        emit("count", len(rows))
    elif options.stage == "evidence":
        pipeline.save_evidence(out, evidence(options.repo, options.kind, options.id))
    elif options.stage == "propose":
        data = pipeline.load_evidence(out)
        with tempfile.TemporaryDirectory() as directory:
            result, patch = propose(data, directory)
        pipeline.save(out, data, result, patch)
        emit("state", result["state"])
        summarize(
            "Proposed security fix",
            [(data["repo"], data["kind"], result["state"], next_step(data["repo"], data["kind"], result["state"]))],
            ("Repository", "Alerts", "Outcome", "Next step"),
        )
        # A usage limit or outage should be visible and must not count as an attempt.
        return 1 if result["state"] == "agent-unavailable" else 0
    elif options.stage == "normalize":
        data, result = pipeline.load_saved(out)
        patch, resolved = pipeline.with_verdict(
            lambda: normalize(data, result, (out / "fix.patch").read_bytes(), options.work)
        )
        (out / "verified.patch").write_bytes(patch)
        (out / "resolved.json").write_text(json.dumps(resolved), encoding="utf-8")
    elif options.stage == "test":
        data, _ = pipeline.load_saved(out)
        tree = Tree(options.work)
        pipeline.with_verdict(lambda: run_stage(data["repo"], tree, owners(tree, paths(data)), "verify"))
    elif options.stage == "publish":
        data, result = pipeline.load_saved(out)
        with tempfile.TemporaryDirectory() as directory:
            url = publish(
                data,
                result,
                (out / "verified.patch").read_bytes(),
                json.loads((out / "resolved.json").read_text()),
                directory,
            )
        summarize("Published security fix", [(data["repo"], data["kind"], url or "a pull request already exists")])
    return 0


if __name__ == "__main__":
    try:
        # Outside CI the full message helps; in CI it could name an alert.
        run(main, private=bool(os.getenv("GITHUB_ACTIONS")))
    except PolicyViolation as error:
        # The message names the file, which would point at an unfixed alert in a public log.
        raise SystemExit(
            "Patch rejected by policy" if os.getenv("GITHUB_ACTIONS") else f"Patch rejected by policy: {error}"
        ) from None
