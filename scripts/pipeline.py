"""Steps shared by the repair and security pipelines; each script keeps its own planning and publishing."""

import base64
import json
import os
import re
import subprocess
import time
from pathlib import Path

import agent
from common import OWNER, ROOT, CatalogError, api, check_catalog, load
from patch_policy import PROFILES, PolicyViolation, Tree, inspect, modules

EVIDENCE_LIMIT = 120_000
FIX_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["outcome", "root_cause", "summary", "human_action"],
    "properties": {
        "outcome": {"type": "string", "enum": ["fixed", "refresh-lockfiles", "no-safe-fix"]},
        "root_cause": {"type": "string"},
        "summary": {"type": "string"},
        "human_action": {"type": "string"},
    },
}
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "risk", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["approve", "reject"]},
        "risk": {"type": "string", "enum": ["low", "medium", "high"]},
        "findings": {"type": "array", "items": {"type": "string"}},
    },
}
NO_ANSWER = {"provider": None, "reviewer": None, "report": None, "review": None, "reason": None}


class VerificationFailed(RuntimeError):
    """The fix itself did not hold up, as opposed to a runner or network problem."""


def policy():
    check_catalog()
    return load("catalog/maintenance.json")


def repo_path(name):
    if name not in policy()["repositories"]:
        raise CatalogError(f"{name} is not on the maintenance allowlist: " + ", ".join(policy()["repositories"]))
    return f"repos/{OWNER}/{name}"


def prompt(name):
    return (ROOT / "prompts" / name).read_text(encoding="utf-8")


# --- propose ----------------------------------------------------------------


def propose(data, work, prompts, schema=FIX_SCHEMA):
    """Return (result, patch). Every failure mode yields a state; none yields an unchecked patch."""
    limits = policy()["agent"]["limits"]
    tree = Tree(work).checkout(data["repo"], data["head"], data["base"])
    context = agent.untrusted("evidence", json.dumps(data, indent=1, ensure_ascii=False)[:EVIDENCE_LIMIT])
    result = {"state": "agent-unavailable", **NO_ANSWER}
    try:
        result["provider"], result["report"] = agent.run(
            prompt(prompts[0]) + "\n\n" + context, schema, tree.src, edit=True, reset=tree.reset
        )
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
        inspect(tree, limits, data["base"], authored=True)
    except PolicyViolation as error:
        return {**result, "state": "rejected-by-policy", "reason": str(error)}, b""
    # Prefer the other vendor's model as reviewer; fall back to a fresh session of the same one.
    order = sorted(policy()["agent"]["providers"], key=lambda p: p == result["provider"])
    question = "\n\n".join([prompt(prompts[1]), context, agent.untrusted("patch", patch.decode("utf-8", "replace"))])
    try:
        result["reviewer"], result["review"] = agent.run(
            question, REVIEW_SCHEMA, tree.src, order=order, reset=tree.reset
        )
    except agent.AgentError as error:
        return {**result, "state": "agent-unavailable", "reason": f"reviewer: {error}"}, b""
    if result["review"]["verdict"] != "approve" or result["review"]["risk"] == "high":
        return {**result, "state": "rejected-by-review"}, b""
    return {**result, "state": "ready"}, patch


# --- verify -----------------------------------------------------------------

# Commands that mostly download packages, so a failure is worth another try.
FETCHES = ("npm ci", "npm install", "bun install", "uv sync", "uv lock", "go mod ")
FETCH_ATTEMPTS = 3


def project_env():
    """Environment for project code: no credentials, and no files that steer later workflow steps."""
    steering = {"GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH", "GITHUB_STATE", "GITHUB_STEP_SUMMARY"}
    return {
        k: v
        for k, v in os.environ.items()
        if k not in steering and not k.upper().endswith(("TOKEN", "API_KEY", "SECRET", "PASSWORD"))
    }


def commands(repo, profile, directory, stage):
    if stage == "normalize":
        return PROFILES[profile]["normalize"]
    override = policy()["agent"]["verify"].get(repo, {})
    return override.get(f"{profile}:{directory}", PROFILES[profile]["verify"])


def pinned_npm(directory):
    """`npm` at the exact version the project pins, because engine-strict projects refuse any other."""
    try:
        pin = json.loads((directory / "package.json").read_text(encoding="utf-8")).get("packageManager")
    except (OSError, ValueError, AttributeError):
        return "npm"
    # The value reaches a shell and comes from the project, so accept only a plain version.
    match = re.fullmatch(
        r"npm@([0-9]+\.[0-9]+\.[0-9]+)(\+[a-z0-9]+\.[A-Za-z0-9]+)?", pin if isinstance(pin, str) else ""
    )
    return f"npx --yes npm@{match[1]}" if match else "npm"


def run_stage(repo, tree, targets, stage):
    env = project_env()
    for profile, directory in targets:
        npm = pinned_npm(tree.src / directory)
        for line in commands(repo, profile, directory, stage):
            attempts = FETCH_ATTEMPTS if line.startswith(FETCHES) else 1
            for attempt in range(1, attempts + 1):
                print(f"[{profile}:{directory}] {line}", flush=True)
                # Commands come from this repository's reviewed policy, never from the agent or the PR.
                # Of the project's own values, only its npm version is used.
                if not subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", re.sub(r"^npm(?= )", npm, line)],
                    cwd=tree.src / directory,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    check=False,
                ).returncode:
                    break
                if attempt == attempts:
                    raise VerificationFailed(f"{line} failed in {directory}")
                time.sleep(10 * attempt)


def owners(tree, paths):
    """Modules touched by the pull request or the patch. Needs no API call, hence no token."""
    targets = modules(tree.src, paths + [path for *_, path in tree.changes()])
    if not targets:
        raise VerificationFailed("No supported module owns the changed files")
    return targets


def with_verdict(step, detail=False):
    """Run a verify step. Only a verdict about the fix is reported; a crash or an outage leaves none.

    `detail` also reports what failed, which may name a file: never use it for a security alert.
    """
    try:
        return step()
    except (VerificationFailed, PolicyViolation) as error:
        emit("verdict", "failed")
        if detail:
            emit("failed", agent.plain(str(error), 300))
        raise


# --- publish ----------------------------------------------------------------


def review_lines(review):
    if not review:
        return []
    return [
        f"**Review:** {review['verdict']}, {review['risk']} risk",
        "",
        *(f"- {agent.plain(f, 300)}" for f in review["findings"][:8]),
        "",
    ]


def signature(result):
    authors = f"Written by {result.get('provider')}" + (
        f", reviewed by {result['reviewer']}" if result.get("reviewer") else ""
    )
    return f"_{authors}, run by [repo-index](https://github.com/{OWNER}/repo-index). Never merges._"


def file_changes(tree):
    additions, deletions = [], []
    for status, _, _, path in tree.changes():
        if status == "D":
            deletions.append({"path": path})
        else:
            additions.append(
                {"path": path, "contents": base64.b64encode(tree.git("cat-file", "blob", f":{path}")).decode()}
            )
    return {"additions": additions, "deletions": deletions}


COMMIT = """mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }"""


def push(repo, branch, head, tree, provider, headline):
    """Create one signed commit. GitHub rejects it atomically if the branch moved."""
    response = api(
        "graphql",
        data={
            "query": COMMIT,
            "variables": {
                "input": {
                    "branch": {"repositoryNameWithOwner": f"{OWNER}/{repo}", "branchName": branch},
                    "expectedHeadOid": head,
                    "message": {"headline": headline, "body": f"Automated repair by repo-index ({provider})."},
                    "fileChanges": file_changes(tree),
                }
            },
        },
    )
    if response.get("errors"):
        raise RuntimeError("Commit refused; the branch may have moved")
    return response["data"]["createCommitOnBranch"]["commit"]["oid"]


# --- files, outputs and arguments -------------------------------------------


def emit(name, value):
    if target := os.getenv("GITHUB_OUTPUT"):
        with open(target, "a", encoding="utf-8") as output:
            output.write(f"{name}={value}\n")


def save_evidence(directory, data):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "evidence.json").write_text(json.dumps(data), encoding="utf-8")


def load_evidence(directory):
    return json.loads((directory / "evidence.json").read_text(encoding="utf-8"))


def save(directory, data, result, patch):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result.json").write_text(
        json.dumps({"data": data, "result": result}, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (directory / "fix.patch").write_bytes(patch)


def load_saved(directory):
    saved = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    return saved["data"], saved["result"]


def attempted_ids(path):
    """Ids at the end of the cache keys listed in a file; see .github/actions/list-attempts."""
    return {key.rsplit("-", 1)[1] for key in path.read_text(encoding="utf-8").split() if "-" in key} if path else set()


def add_stages(stages):
    """Register the stages both pipelines have. Returns their parsers by name."""
    parsers = {"plan": stages.add_parser("plan")}
    parsers["plan"].add_argument("--repo")
    parsers["plan"].add_argument("--mode", default="dry-run", help="shown in the summary; planning never writes")
    parsers["plan"].add_argument("--attempted", type=Path, help="file of cache keys that end in an attempted id")
    for name in ("evidence", "propose", "normalize", "test", "publish", "local"):
        item = parsers[name] = stages.add_parser(name)
        item.add_argument(
            "--out", type=Path, required=name != "local", default=Path("repair-output"), help="artifact directory"
        )
        if name in {"evidence", "local"}:
            item.add_argument("--repo", required=True)
        if name in {"normalize", "test"}:
            item.add_argument("--work", type=Path, required=True)
        if name == "local":
            item.add_argument("--verify", action="store_true", help="also run the build and tests here")
    return parsers
