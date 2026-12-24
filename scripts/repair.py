"""Agent repair of failing dependency PRs, split so no step holds two kinds of power.

plan      public reads only               choose PRs and emit the job matrix
evidence  read-only GitHub token          collect CI failure logs
propose   subscription credential only    agent edits files, second agent reviews
verify    no credentials at all           refresh lockfiles, build and test
publish   write token for one repository  commit and comment; runs no project code
local     your own CLI login              evidence + propose + verify, never publishes
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
import agent
from common import OWNER, ROOT, api, check_catalog, download_log, load, paginate
from maintenance import FAILED, check_runs, latest_checks, observe
from patch_policy import PROFILES, PolicyViolation, Tree, inspect, modules, supported

MARKER = "<!-- repo-index-repair head="
LOG_TAIL = 24_000
EVIDENCE_LIMIT = 120_000
FIX_SCHEMA = {"type": "object", "additionalProperties": False,
    "required": ["outcome", "root_cause", "summary", "human_action"],
    "properties": {"outcome": {"type": "string", "enum": ["fixed", "refresh-lockfiles", "no-safe-fix"]},
                   "root_cause": {"type": "string"}, "summary": {"type": "string"}, "human_action": {"type": "string"}}}
REVIEW_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["verdict", "risk", "findings"],
    "properties": {"verdict": {"type": "string", "enum": ["approve", "reject"]},
                   "risk": {"type": "string", "enum": ["low", "medium", "high"]},
                   "findings": {"type": "array", "items": {"type": "string"}}}}

def policy():
    check_catalog()
    return load("catalog/maintenance.yaml")

def repo_path(name):
    if name not in policy()["repositories"]:
        raise ValueError("Repository is not on the maintenance allowlist")
    return f"repos/{OWNER}/{name}"

def prompt(name):
    return (ROOT / "prompts" / name).read_text(encoding="utf-8")

# --- plan -------------------------------------------------------------------

def attempted_heads(comments):
    """Commits already attempted. Only app-authored markers count, so outsiders cannot forge them."""
    return [c["body"].split(MARKER, 1)[1].split(" ", 1)[0] for c in comments
            if (c.get("user") or {}).get("type") == "Bot" and MARKER in (c.get("body") or "")]

def skip_reason(row, heads, paths, limits):
    if row["state"] != "failure-observed":
        return row["state"]
    if not row["settled"]:
        return "checks still running"
    if row.get("conflicted"):
        return "merge conflict; the dependency bot must rebase"
    if row["head"] in heads:
        return "this commit was already attempted"
    if len(heads) >= limits["max_attempts_per_pr"]:
        return "attempt limit reached"
    if not supported(paths):
        return "no supported dependency manifest changed"
    return None

def plan(only_repo=None, only_pr=None):
    config = policy()
    limits = config["agent"]["limits"]
    if only_repo:
        repo_path(only_repo)
        config = {**config, "repositories": [only_repo]}
    rows, errors = observe(config)
    chosen = []
    for row in rows:
        if only_pr and row["pr"] != only_pr:
            continue
        path = f"repos/{OWNER}/{row['repo']}"
        heads, files = [], []
        if row["state"] == "failure-observed":
            heads = attempted_heads(paginate(path + f"/issues/{row['pr']}/comments"))
            files = [f["filename"] for f in paginate(path + f"/pulls/{row['pr']}/files")]
        reason = skip_reason(row, heads, files, limits)
        if not reason and len(chosen) >= limits["max_prs_per_run"]:
            reason = "run limit reached"
        print(f"{row['repo']}#{row['pr']}: {reason or 'selected'}", file=sys.stderr)
        if not reason:
            chosen.append({"repo": row["repo"], "pr": row["pr"], "head": row["head"]})
    for error in errors:
        print(f"::warning::{error['repo']}: could not be observed ({error['reason']})", file=sys.stderr)
    return chosen

# --- evidence ---------------------------------------------------------------

def live_pull(repo, number, head):
    """Fetch the PR and confirm it is still the open same-repository PR we planned for."""
    pull = api(repo_path(repo) + f"/pulls/{number}")
    if (pull["state"] != "open" or pull["head"]["sha"] != head
            or (pull["head"].get("repo") or {}).get("full_name") != f"{OWNER}/{repo}"
            or pull["user"]["login"] not in policy()["bot_accounts"]):
        return None
    return pull

def evidence(repo, number, head):
    pull = live_pull(repo, number, head)
    if pull is None:
        raise RuntimeError("Pull request changed since planning; retry on the next run")
    path = repo_path(repo)
    failures = []
    for check in latest_checks(check_runs(path, head), head):
        if check.get("conclusion") not in FAILED:
            continue
        log = download_log(path + f"/actions/jobs/{check['id']}/logs", LOG_TAIL) if (check.get("app") or {}).get("slug") == "github-actions" else None
        notes = api(path + f"/check-runs/{check['id']}/annotations", {"per_page": 30}, missing_ok=True) or []
        failures.append({"check": check["name"], "log_tail": log, "log_available": log is not None,
                         "annotations": [{k: n.get(k) for k in ("path", "start_line", "message")} for n in notes]})
    for status in api(path + f"/commits/{head}/status", {"per_page": 100})["statuses"]:
        if status["state"] in {"failure", "error"}:
            failures.append({"check": status["context"], "log_tail": None, "log_available": False,
                             "annotations": [{"message": status.get("description")}]})
    # Renovate explains lockfile problems in a comment on its own pull request.
    notes = [c["body"][:6000] for c in paginate(path + f"/issues/{number}/comments") if c["user"]["login"] == pull["user"]["login"]][-3:]
    files = [{"filename": f["filename"], "patch": (f.get("patch") or "")[:6000]} for f in paginate(path + f"/pulls/{number}/files")]
    return {"repo": repo, "pr": number, "head": head, "base": pull["base"]["sha"], "branch": pull["head"]["ref"],
            "title": pull["title"], "body": (pull.get("body") or "")[:8000], "files": files, "failures": failures, "bot_comments": notes}

# --- propose ----------------------------------------------------------------

def propose(data, work, prompts=("repair.md", "review.md"), schema=FIX_SCHEMA):
    """Return (result, patch). Every failure mode yields a state; none yields an unchecked patch."""
    limits = policy()["agent"]["limits"]
    tree = Tree(work).checkout(data["repo"], data["head"], data["base"])
    context = agent.untrusted("evidence", json.dumps(data, indent=1, ensure_ascii=False)[:EVIDENCE_LIMIT])
    result = {"state": "agent-unavailable", "provider": None, "reviewer": None, "report": None, "review": None, "reason": None}
    try:
        result["provider"], result["report"] = agent.run(prompt(prompts[0]) + "\n\n" + context, schema, tree.src, edit=True, reset=tree.reset)
    except agent.AgentError as error:
        return {**result, "reason": str(error)}, b""
    patch = tree.patch()
    outcome = result["report"]["outcome"]
    if outcome == "refresh-lockfiles" and not patch.strip():
        # Nothing to review: verify regenerates the lockfiles with the ecosystem's own tool.
        return {**result, "state": "ready"}, b""
    if outcome == "no-safe-fix" or not patch.strip():
        return {**result, "state": "no-safe-fix"}, b""
    try:
        agent.assert_no_secrets(patch.decode("utf-8", "replace"))
        inspect(tree, limits, data["base"])
    except PolicyViolation as error:
        return {**result, "state": "rejected-by-policy", "reason": str(error)}, b""
    # Prefer the other vendor's model as reviewer; fall back to a fresh session of the same one.
    order = sorted(policy()["agent"]["providers"], key=lambda p: p == result["provider"])
    question = "\n\n".join([prompt(prompts[1]), context, agent.untrusted("patch", patch.decode("utf-8", "replace"))])
    try:
        result["reviewer"], result["review"] = agent.run(question, REVIEW_SCHEMA, tree.src, order=order, reset=tree.reset)
    except agent.AgentError as error:
        return {**result, "state": "agent-unavailable", "reason": f"reviewer: {error}"}, b""
    if result["review"]["verdict"] != "approve" or result["review"]["risk"] == "high":
        return {**result, "state": "rejected-by-review"}, b""
    return {**result, "state": "ready"}, patch

# --- verify -----------------------------------------------------------------

def commands(repo, profile, directory, stage):
    if stage == "normalize":
        return PROFILES[profile]["normalize"]
    override = policy()["agent"]["verify"].get(repo, {})
    return override.get(f"{profile}:{directory}", PROFILES[profile]["verify"])

def run_stage(repo, tree, targets, stage):
    # Already true in CI; on the owner's machine this keeps tokens away from project code.
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith(("TOKEN", "API_KEY", "SECRET", "PASSWORD"))}
    for profile, directory in targets:
        for line in commands(repo, profile, directory, stage):
            print(f"[{profile}:{directory}] {line}", flush=True)
            # Commands come from this repository's reviewed policy, never from the agent or the PR.
            if subprocess.run(["bash", "-euo", "pipefail", "-c", line], cwd=tree.src / directory, env=env, stdin=subprocess.DEVNULL).returncode:
                raise RuntimeError(f"{line} failed in {directory}")

def owners(tree, paths):
    """Modules touched by the pull request or the patch. Needs no API call, hence no token."""
    targets = modules(tree.src, paths + [path for *_, path in tree.changes()])
    if not targets:
        raise RuntimeError("No supported module owns the changed files")
    return targets

def normalize(repo, head, base, paths, work, patch):
    """Apply the patch, refresh lockfiles and re-check the result."""
    tree = Tree(work).checkout(repo, head, base)
    tree.apply(patch)
    run_stage(repo, tree, owners(tree, paths), "normalize")
    if not inspect(tree, policy()["agent"]["limits"], base):
        raise RuntimeError("Nothing changed after refreshing lockfiles")
    return tree.patch()

# --- publish ----------------------------------------------------------------

def comment_body(row, state, result, commit=None):
    report, review = result.get("report") or {}, result.get("review") or {}
    titles = {"ready": "Fix pushed", "no-safe-fix": "No safe automatic fix", "rejected-by-policy": "Fix discarded by policy",
              "rejected-by-review": "Fix discarded by review", "verification-failed": "Fix discarded: verification failed"}
    lines = [f"### Dependency repair: {titles[state]}", ""]
    if report:
        lines += [f"**Root cause:** {agent.plain(report['root_cause'], 900)}", "",
                  f"**{'Change' if state == 'ready' else 'Assessment'}:** {agent.plain(report['summary'], 900)}", ""]
        if report["human_action"].strip():
            lines += [f"**For a human:** {agent.plain(report['human_action'], 600)}", ""]
    if state == "rejected-by-policy":
        lines += [f"**Rule:** {agent.plain(result['reason'] or '', 300)}", ""]
    if review:
        lines += [f"**Review:** {review['verdict']}, {review['risk']} risk", ""]
        lines += [f"- {agent.plain(f, 300)}" for f in review["findings"][:8]] + [""]
    if commit:
        lines += [f"Pushed {commit}. The checks in the repo-index policy passed in an isolated runner; this repository's own CI and a human review still decide the merge.", ""]
    authors = f"Written by {result.get('provider')}" + (f", reviewed by {result['reviewer']}" if result.get("reviewer") else "")
    lines += [f"_{authors}, run by [repo-index](https://github.com/{OWNER}/repo-index). Never merges._",
              f"{MARKER}{row['head']} state={state} -->"]
    return "\n".join(lines)

def file_changes(tree):
    additions, deletions = [], []
    for status, _, _, path in tree.changes():
        if status == "D":
            deletions.append({"path": path})
        else:
            additions.append({"path": path, "contents": base64.b64encode(tree.git("cat-file", "blob", f":{path}")).decode()})
    return {"additions": additions, "deletions": deletions}

COMMIT = """mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }"""

def push(repo, branch, head, tree, provider, headline="fix: adapt to dependency update"):
    """Create one signed commit. GitHub rejects it atomically if the branch moved."""
    response = api("graphql", data={"query": COMMIT, "variables": {"input": {
        "branch": {"repositoryNameWithOwner": f"{OWNER}/{repo}", "branchName": branch},
        "expectedHeadOid": head,
        "message": {"headline": headline, "body": f"Automated repair by repo-index ({provider})."},
        "fileChanges": file_changes(tree)}}})
    if response.get("errors"):
        raise RuntimeError("Commit refused; the branch may have moved")
    return response["data"]["createCommitOnBranch"]["commit"]["oid"]

def publish(row, result, patch, verified, live, work):
    state = result["state"]
    if state == "agent-unavailable":
        raise RuntimeError(f"No agent answer, nothing recorded: {result['reason']}")
    if state == "ready" and not verified:
        state = "verification-failed"
    pull = live_pull(row["repo"], row["pr"], row["head"])
    if pull is None:
        return "Pull request changed during the run; nothing published."
    commit = None
    if state == "ready":
        tree = Tree(work).checkout(row["repo"], row["head"], pull["base"]["sha"])
        tree.apply(patch)
        # The patch came from a job that ran project code, so check it again.
        inspect(tree, policy()["agent"]["limits"], pull["base"]["sha"])
        if not tree.changes():
            raise RuntimeError("Verified patch is empty")
        if live:
            commit = push(row["repo"], pull["head"]["ref"], row["head"], tree, result["provider"])
    body = comment_body(row, state, result, commit)
    if live:
        api(repo_path(row["repo"]) + f"/issues/{row['pr']}/comments", data={"body": body})
        return body
    return "**Dry run: nothing was pushed or posted.**\n\n" + body

# --- command line -----------------------------------------------------------

def emit(name, value):
    if target := os.getenv("GITHUB_OUTPUT"):
        with open(target, "a", encoding="utf-8") as output:
            output.write(f"{name}={value}\n")

def save(directory, result, patch):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (directory / "fix.patch").write_bytes(patch)

def local(options):
    """Whole pipeline minus publishing, on the owner's machine and CLI login."""
    if os.getenv("GITHUB_ACTIONS"):
        raise RuntimeError("local is for your own machine; use the workflow in CI")
    os.environ[agent.LOCAL_LOGIN] = "1"
    head = options.head or api(repo_path(options.repo) + f"/pulls/{options.pr}")["head"]["sha"]
    data = evidence(options.repo, options.pr, head)
    paths = [f["filename"] for f in data["files"]]
    with tempfile.TemporaryDirectory() as directory:
        result, patch = propose(data, Path(directory) / "propose")
        if result["state"] == "ready" and options.verify:
            print("Verifying: this runs the pull request's code on your machine.", file=sys.stderr)
            work = Path(directory) / "verify"
            patch = normalize(options.repo, head, data["base"], paths, work, patch)
            tree = Tree(work)
            run_stage(options.repo, tree, owners(tree, paths), "verify")
    save(options.out, result, patch)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Saved to {options.out}; nothing was pushed.")

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stages = parser.add_subparsers(dest="stage", required=True)
    item = stages.add_parser("plan")
    item.add_argument("--repo")
    item.add_argument("--pr", type=int)
    for name in ("evidence", "propose", "normalize", "test", "publish", "local"):
        item = stages.add_parser(name)
        item.add_argument("--out", type=Path, required=name != "local", default=Path("repair-output"), help="artifact directory")
        if name == "propose":
            continue
        item.add_argument("--repo", required=True)
        item.add_argument("--pr", type=int, required=True)
        item.add_argument("--head", required=name != "local")
        if name in {"normalize", "test"}:
            item.add_argument("--work", type=Path, required=True)
        if name == "publish":
            item.add_argument("--verified", action="store_true")
            item.add_argument("--live", action="store_true")
        if name == "local":
            item.add_argument("--verify", action="store_true", help="also run the build and tests here")
    options = parser.parse_args()
    if options.stage == "plan":
        rows = plan(options.repo or None, options.pr)
        print(json.dumps(rows))
        emit("matrix", json.dumps(rows))
        emit("count", len(rows))
        return
    if options.stage == "local":
        return local(options)
    out = options.out
    if options.stage == "evidence":
        out.mkdir(parents=True, exist_ok=True)
        (out / "evidence.json").write_text(json.dumps(evidence(options.repo, options.pr, options.head)), encoding="utf-8")
    elif options.stage == "propose":
        data = json.loads((out / "evidence.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            result, patch = propose(data, directory)
        save(out, {**result, "base": data["base"], "paths": [f["filename"] for f in data["files"]]}, patch)
        emit("state", result["state"])
        print(f"Outcome: {result['state']}" + (f" ({result['reason']})" if result["reason"] else ""))
    elif options.stage == "normalize":
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        patch = normalize(options.repo, options.head, result["base"], result["paths"], options.work, (out / "fix.patch").read_bytes())
        (out / "verified.patch").write_bytes(patch)
    elif options.stage == "test":
        tree = Tree(options.work)
        paths = json.loads((out / "result.json").read_text(encoding="utf-8"))["paths"]
        run_stage(options.repo, tree, owners(tree, paths), "verify")
    elif options.stage == "publish":
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        final = out / "verified.patch"
        row = {"repo": options.repo, "pr": options.pr, "head": options.head}
        with tempfile.TemporaryDirectory() as directory:
            body = publish(row, result, final.read_bytes() if final.exists() else b"", options.verified and final.exists(), options.live, directory)
        print(body)
        if summary := os.getenv("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as output:
                output.write(f"## {options.repo}#{options.pr}\n\n{body}\n")

if __name__ == "__main__":
    main()
