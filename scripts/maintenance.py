"""Read-only PR status report; never dumps logs or executes PR code."""

import argparse
import json
import sys

from common import OWNER, api, check_catalog, load, paginate, public_repo, pull_link, run, summary, table, why

FAILED = {"failure", "timed_out", "action_required", "startup_failure"}

# Renovate's own advisory statuses say nothing about whether the update builds.
ADVISORY = {"renovate/stability-days", "renovate/merge-confidence"}


def legacy_states(statuses):
    """States of the commit statuses that matter; the combined state includes advisory ones."""
    if "statuses" not in statuses:
        return {statuses.get("state")} - {None}
    return {s["state"] for s in statuses["statuses"] if s["context"] not in ADVISORY}


def latest_checks(checks, sha):
    """Keep the newest run of each check that belongs to this exact commit."""
    latest = {}
    for c in sorted((c for c in checks if c.get("head_sha") == sha), key=lambda x: x.get("id", 0)):
        latest[(c.get("app", {}).get("id"), c.get("name"))] = c
    return list(latest.values())


def classify(repo, pr, checks, statuses):
    sha = pr["head"]["sha"]
    checks = latest_checks(checks, sha)
    failed = any(c.get("conclusion") in FAILED for c in checks)
    legacy = legacy_states(statuses)
    failed |= bool(legacy & {"failure", "error"})
    pending = any(c.get("status") != "completed" for c in checks) or "pending" in legacy
    # A green subset cannot establish all required branch checks.
    state = "failure-observed" if failed else "pending-or-unknown" if pending or not checks else "no-failure-observed"
    return {"repo": repo, "pr": pr["number"], "head": sha, "state": state, "settled": not pending}


def check_runs(path, sha):
    # GitHub check-runs uses an envelope; paginate manually.
    checks = []
    page = 1
    while True:
        batch = api(path + f"/commits/{sha}/check-runs", {"per_page": 100, "page": page})["check_runs"]
        checks.extend(batch)
        if len(batch) < 100:
            return checks
        page += 1


def observe(policy):
    """Return (results, errors) for open same-repository bot PRs."""
    result = []
    errors = []
    for name in policy["repositories"]:
        path = f"repos/{OWNER}/{name}"
        try:
            info = api(path)
            if not public_repo(info):
                raise ValueError("Not a public owned non-fork repository")
            if info.get("archived"):
                continue  # Read-only: nothing can be pushed or merged there.
            for pr in paginate(path + "/pulls", {"state": "open"}):
                if pr.get("user", {}).get("login") not in policy["bot_accounts"]:
                    continue
                if pr.get("draft") or (pr.get("head", {}).get("repo") or {}).get("full_name") != f"{OWNER}/{name}":
                    continue
                sha = pr["head"]["sha"]
                checks = check_runs(path, sha)
                statuses = api(path + f"/commits/{sha}/status", {"per_page": 100})
                # Re-read before reporting to prevent stale-head attribution.
                live = api(path + f"/pulls/{pr['number']}")
                if live["state"] != "open" or live["head"]["sha"] != sha:
                    result.append({"repo": name, "pr": pr["number"], "head": sha, "state": "stale", "settled": False})
                else:
                    row = classify(name, pr, checks, statuses)
                    row["conflicted"] = live.get("mergeable_state") == "dirty"
                    result.append(row)
        except (RuntimeError, ValueError, KeyError, OSError) as error:
            errors.append({"repo": name, "state": "unknown", "reason": why(error)})
    return result, errors


LABELS = {
    "failure-observed": "Failing",
    "pending-or-unknown": "Pending or unknown",
    "stale": "Changed while reading",
    "unknown": "Could not be read",
}


def report(result, errors):
    """Markdown for the run page. Pull requests without an observed failure are only counted."""
    quiet = sum(r["state"] == "no-failure-observed" for r in result)
    counts = [f"{sum(r['state'] == state for r in result + errors)} {label.lower()}" for state, label in LABELS.items()]
    rows = [
        (
            r["repo"],
            pull_link(r["repo"], r["pr"]) if "pr" in r else "",
            LABELS[r["state"]]
            + (f" ({r['reason']})" if "reason" in r else ", merge conflict" if r.get("conflicted") else ""),
        )
        for state in LABELS
        for r in result + errors
        if r["state"] == state
    ]
    text = f"## Maintenance audit\n\n{len(result)} open bot pull requests: {quiet} with no observed failure, {', '.join(counts[:3])}. {len(errors)} repositories could not be read.\n\n"
    return text + (table(["Repository", "Pull request", "State"], rows) if rows else "")


def main():
    argparse.ArgumentParser(description=__doc__ + " Prints JSON.").parse_args()
    check_catalog()
    result, errors = observe(load("catalog/maintenance.json"))
    text = report(result, errors)
    summary(text)
    print(text, file=sys.stderr)
    print(json.dumps({"results": result, "errors": errors}, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    run(main)
