"""Agent repair of failing dependency PRs, split so no step holds two kinds of power.

plan      public reads only               choose PRs and emit the job matrix
evidence  read-only GitHub token          collect CI failure logs
propose   subscription credential only    agent edits files, second agent reviews
verify    no credentials at all           refresh lockfiles, build and test
publish   write token for one repository  commit and comment; runs no project code
local     your own CLI login              evidence + propose + verify, never publishes
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path, PurePosixPath

import agent
import pipeline
from common import OWNER, api, download_log, paginate, pull_link, run, summary, table, why
from maintenance import FAILED, check_runs, latest_checks, observe
from patch_policy import GENERATED, Tree, inspect, supported
from pipeline import VerificationFailed, emit, owners, policy, push, repo_path, run_stage

MARKER = "<!-- repo-index-repair head="
# Together these stay below the evidence limit, so a large update cannot crowd out the failure logs.
LOG_TAIL, ALL_LOGS = 24_000, 45_000
FILE_PATCH, ALL_PATCHES = 6_000, 24_000

# --- plan -------------------------------------------------------------------


def attempted_heads(comments):
    """Commits already attempted. Only app-authored markers count, so outsiders cannot forge them."""
    return [
        c["body"].split(MARKER, 1)[1].split(" ", 1)[0]
        for c in comments
        if (c.get("user") or {}).get("type") == "Bot" and MARKER in (c.get("body") or "")
    ]


def skip_reason(row, heads, paths, limits, attempted=()):
    if row["state"] != "failure-observed":
        return row["state"]
    if not row["settled"]:
        return "checks still running"
    if row.get("conflicted"):
        return "merge conflict; the dependency bot must rebase"
    if row["head"] in heads or row["head"] in attempted:
        return "this commit was already attempted"
    if len(heads) >= limits["max_attempts_per_pr"]:
        return "attempt limit reached"
    if not supported(paths):
        return "no supported dependency manifest changed"
    return None


def plan(only_repo=None, only_pr=None, attempted=()):
    """Choose pull requests. `attempted` holds commits a dry run already tried, since it posts no marker.

    Returns (items, notes), where notes are (repository, pull request or None, result) for the summary.
    """
    config = policy()
    limits = config["agent"]["limits"]
    if only_repo:
        repo_path(only_repo)
        config = {**config, "repositories": [only_repo]}
    rows, errors = observe(config)
    chosen, notes = [], []
    for row in rows:
        if only_pr and row["pr"] != only_pr:
            continue
        path = f"repos/{OWNER}/{row['repo']}"
        heads, files = [], []
        if row["state"] == "failure-observed":
            try:
                heads = attempted_heads(paginate(path + f"/issues/{row['pr']}/comments"))
                files = [f["filename"] for f in paginate(path + f"/pulls/{row['pr']}/files")]
            except RuntimeError as error:
                print(f"::warning::{row['repo']}#{row['pr']}: could not be read ({error})", file=sys.stderr)
                notes.append((row["repo"], row["pr"], f"Could not be read ({why(error)})"))
                continue
        reason = skip_reason(row, heads, files, limits, attempted)
        if not reason and len(chosen) >= limits["max_prs_per_run"]:
            reason = "run limit reached"
        print(f"{row['repo']}#{row['pr']}: {reason or 'selected'}", file=sys.stderr)
        notes.append((row["repo"], row["pr"], f"Skipped: {reason}" if reason else "Selected"))
        if not reason:
            chosen.append({"repo": row["repo"], "pr": row["pr"], "head": row["head"]})
    for error in errors:
        print(f"::warning::{error['repo']}: could not be observed ({error['reason']})", file=sys.stderr)
        notes.append((error["repo"], None, f"Could not be read ({error['reason']})"))
    return chosen, notes


def plan_summary(mode, notes):
    count = lambda word: sum(result.startswith(word) for *_, result in notes)
    text = f"## Dependency repair plan ({mode})\n\n{count('Selected')} selected, {count('Skipped')} skipped, {count('Could not')} could not be read\n\n"
    rows = [(repo, pull_link(repo, pr) if pr else "", result) for repo, pr, result in notes]
    return text + (
        table(["Repository", "Pull request", "Result"], rows)
        if rows
        else "No open Dependabot or Renovate pull request matched.\n\n"
    )


# --- evidence ---------------------------------------------------------------


def live_pull(repo, number, head):
    """Fetch the PR and confirm it is still the open same-repository PR we planned for."""
    pull = api(repo_path(repo) + f"/pulls/{number}")
    if (
        pull["state"] != "open"
        or pull["head"]["sha"] != head
        or (pull["head"].get("repo") or {}).get("full_name") != f"{OWNER}/{repo}"
        or pull["user"]["login"] not in policy()["bot_accounts"]
    ):
        return None
    return pull


def evidence(repo, number, head):
    pull = live_pull(repo, number, head)
    if pull is None:
        raise RuntimeError("Pull request changed since planning; retry on the next run")
    path = repo_path(repo)
    failures = []
    failed = [c for c in latest_checks(check_runs(path, head), head) if c.get("conclusion") in FAILED]
    share = min(LOG_TAIL, ALL_LOGS // max(len(failed), 1))
    for check in failed:
        log = (
            download_log(path + f"/actions/jobs/{check['id']}/logs", share)
            if (check.get("app") or {}).get("slug") == "github-actions"
            else None
        )
        notes = (
            api(
                path + f"/check-runs/{check['id']}/annotations",
                {"per_page": max(3, 30 // len(failed))},
                missing_ok=True,
            )
            or []
        )
        failures.append(
            {
                "check": check["name"],
                "log_tail": log,
                "log_available": log is not None,
                "annotations": [
                    {
                        "path": n.get("path"),
                        "start_line": n.get("start_line"),
                        "message": (n.get("message") or "")[:500],
                    }
                    for n in notes
                ],
            }
        )
    for status in api(path + f"/commits/{head}/status", {"per_page": 100})["statuses"]:
        if status["state"] in {"failure", "error"}:
            failures.append(
                {
                    "check": status["context"],
                    "log_tail": None,
                    "log_available": False,
                    "annotations": [{"message": status.get("description")}],
                }
            )
    # Renovate explains lockfile problems in a comment on its own pull request.
    notes = [
        c["body"][:6000]
        for c in paginate(path + f"/issues/{number}/comments")
        if c["user"]["login"] == pull["user"]["login"]
    ][-3:]
    changed = list(paginate(path + f"/pulls/{number}/files"))
    lockfile = lambda f: PurePosixPath(f["filename"]).name in GENERATED
    share = min(FILE_PATCH, ALL_PATCHES // max(sum(not lockfile(f) for f in changed), 1))
    files = [
        {"filename": f["filename"], "patch": "" if lockfile(f) else (f.get("patch") or "")[:share]} for f in changed
    ]
    # Most useful first: the prompt cuts whatever exceeds its limit from the end.
    return {
        "repo": repo,
        "pr": number,
        "head": head,
        "base": pull["base"]["sha"],
        "branch": pull["head"]["ref"],
        "title": pull["title"],
        "failures": failures,
        "bot_comments": notes,
        "body": (pull.get("body") or "")[:8000],
        "files": files,
    }


# --- propose and verify -----------------------------------------------------


def propose(data, work):
    return pipeline.propose(data, work, ("repair.md", "review.md"))


def normalize(data, patch, work):
    """Apply the patch, refresh lockfiles and re-check the result."""
    tree = Tree(work).checkout(data["repo"], data["head"], data["base"])
    tree.apply(patch)
    run_stage(data["repo"], tree, owners(tree, data["paths"]), "normalize")
    if not inspect(tree, policy()["agent"]["limits"], data["base"]):
        raise VerificationFailed("Nothing changed after refreshing lockfiles")
    return tree.patch()


# --- publish ----------------------------------------------------------------


def comment_body(row, state, result, commit=None, failed=""):
    report, review = result.get("report") or {}, result.get("review") or {}
    titles = {
        "ready": "Fix pushed",
        "no-safe-fix": "No safe automatic fix",
        "rejected-by-policy": "Fix discarded by policy",
        "rejected-by-review": "Fix discarded by review",
        "verification-failed": "Fix discarded: verification failed",
    }
    lines = [f"### Dependency repair: {titles[state]}", ""]
    if report:
        lines += [
            f"**Root cause:** {agent.plain(report['root_cause'], 900)}",
            "",
            f"**{'Change' if state == 'ready' else 'Assessment'}:** {agent.plain(report['summary'], 900)}",
            "",
        ]
        if report["human_action"].strip():
            lines += [f"**For a human:** {agent.plain(report['human_action'], 600)}", ""]
    if state == "rejected-by-policy":
        lines += [f"**Rule:** {agent.plain(result['reason'] or '', 300)}", ""]
    if state == "verification-failed" and failed:
        lines += [f"**What failed:** {agent.plain(failed, 300)}", ""]
    lines += pipeline.review_lines(review)
    if commit:
        lines += [
            f"Pushed {commit}. The checks in the repo-index policy passed in an isolated runner; this repository's own CI and a human review still decide the merge.",
            "",
        ]
    lines += [pipeline.signature(result), f"{MARKER}{row['head']} state={state} -->"]
    return "\n".join(lines)


def publish(row, result, patch, verified, live, work, failed=""):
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
            commit = push(
                row["repo"],
                pull["head"]["ref"],
                row["head"],
                tree,
                result["provider"],
                "fix: adapt to dependency update",
            )
    body = comment_body(row, state, result, commit, failed)
    if live:
        api(repo_path(row["repo"]) + f"/issues/{row['pr']}/comments", data={"body": body})
        return body
    return "**Dry run: nothing was pushed or posted.**\n\n" + body


# --- command line -----------------------------------------------------------


def slim(data):
    """What later jobs need. The result becomes a public artifact, so logs stay out of it."""
    return {**{k: data[k] for k in ("repo", "pr", "head", "base")}, "paths": [f["filename"] for f in data["files"]]}


def local(options):
    """Whole pipeline minus publishing, on the owner's machine and CLI login."""
    if os.getenv("GITHUB_ACTIONS"):
        raise RuntimeError("local is for your own machine; use the workflow in CI")
    os.environ[agent.LOCAL_LOGIN] = "1"
    head = options.head or api(repo_path(options.repo) + f"/pulls/{options.pr}")["head"]["sha"]
    data = evidence(options.repo, options.pr, head)
    item = slim(data)
    with tempfile.TemporaryDirectory() as directory:
        result, patch = propose(data, Path(directory) / "propose")
        if result["state"] == "ready" and options.verify:
            print("Verifying: this runs the pull request's code on your machine.", file=sys.stderr)
            work = Path(directory) / "verify"
            patch = normalize(item, patch, work)
            tree = Tree(work)
            run_stage(options.repo, tree, owners(tree, item["paths"]), "verify")
    pipeline.save(options.out, item, result, patch)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"Saved to {options.out}; nothing was pushed.")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parsers = pipeline.add_stages(parser.add_subparsers(dest="stage", required=True))
    parsers["plan"].add_argument("--pr", type=int)
    parsers["publish"].add_argument("--repo", required=True)
    for name in ("evidence", "publish", "local"):
        parsers[name].add_argument("--pr", type=int, required=True)
        parsers[name].add_argument("--head", required=name != "local")
    parsers["publish"].add_argument("--verify-result", required=True, help="result of the verify job")
    parsers["publish"].add_argument("--verdict", default="", help="'failed' if verify judged the fix")
    parsers["publish"].add_argument("--failed", default="", help="what verify reported as failed")
    parsers["publish"].add_argument("--live", action="store_true")
    return parser.parse_args()


def main():
    options = arguments()
    out = getattr(options, "out", None)
    if options.stage == "plan":
        rows, notes = plan(options.repo or None, options.pr, pipeline.attempted_ids(options.attempted))
        summary(plan_summary(options.mode, notes))
        print(json.dumps(rows))
        emit("matrix", json.dumps(rows))
        emit("count", len(rows))
    elif options.stage == "local":
        local(options)
    elif options.stage == "evidence":
        pipeline.save_evidence(out, evidence(options.repo, options.pr, options.head))
    elif options.stage == "propose":
        data = pipeline.load_evidence(out)
        with tempfile.TemporaryDirectory() as directory:
            result, patch = propose(data, directory)
        pipeline.save(out, slim(data), result, patch)
        emit("state", result["state"])
        print(f"Outcome: {result['state']}" + (f" ({result['reason']})" if result["reason"] else ""))
        # A usage limit or outage should be visible and must not count as an attempt.
        if result["state"] == "agent-unavailable":
            summary(
                f"## {data['repo']}#{data['pr']}\n\nNo agent answered, so nothing was recorded and the next run tries again: {agent.plain(result['reason'] or '', 400)}\n"
            )
            return 1
    elif options.stage == "normalize":
        data, _ = pipeline.load_saved(out)
        (out / "verified.patch").write_bytes(
            pipeline.with_verdict(lambda: normalize(data, (out / "fix.patch").read_bytes(), options.work), detail=True)
        )
    elif options.stage == "test":
        data, _ = pipeline.load_saved(out)
        tree = Tree(options.work)
        pipeline.with_verdict(lambda: run_stage(data["repo"], tree, owners(tree, data["paths"]), "verify"), detail=True)
    elif options.stage == "publish":
        _, result = pipeline.load_saved(out)
        verified = options.verify_result == "success"
        if result["state"] == "ready" and not verified and options.verdict != "failed":
            summary(
                f"## {options.repo}#{options.pr}\n\nThe runner stopped before it could judge the fix. Nothing was recorded, so the next run tries again.\n"
            )
            raise RuntimeError(
                "Verification stopped before it could judge the fix; nothing recorded, the next run retries"
            )
        patch = (out / "verified.patch").read_bytes() if verified else b""
        row = {"repo": options.repo, "pr": options.pr, "head": options.head}
        with tempfile.TemporaryDirectory() as directory:
            body = publish(row, result, patch, verified, options.live, directory, options.failed)
        print(body)
        summary(f"## {options.repo}#{options.pr}\n\n{body}\n")
    return 0


if __name__ == "__main__":
    run(main)
