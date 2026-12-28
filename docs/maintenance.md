# Maintenance

| Workflow | Runs | Writes | Needs |
| --- | --- | --- | --- |
| Validate catalogue | every PR and push to `main` | nothing | nothing |
| Refresh public catalogue | weekly | PR in this repository | nothing |
| Read-only maintenance audit | weekly | run summary and JSON artifact | nothing |
| Agent catalogue curation | on demand; weekly if enabled | PR in this repository | subscription |
| Agent dependency repair | on demand; daily if enabled | one commit and one comment on a bot PR | subscription, two GitHub Apps |
| Agent security fixes | on demand; daily if enabled | one PR per group of alerts | subscription, two GitHub Apps |

Everything except the agent steps is plain Python with no dependencies. Agents are used only where judgement is needed: describing a repository, diagnosing a failed update, and reviewing a proposed fix.

Each workflow writes its result to the summary on its run page: what was looked at, what was skipped and why, and what could not be read. Start there when a run is red, or green with nothing to show.

**Schedules can stop.** GitHub [turns off scheduled workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) in a public repository after 60 days without activity. To turn one back on, open it under Actions and choose *Enable workflow*. Merging the weekly refresh PR counts as activity.

## Set up the agents

1. **Choose a subscription credential** and add it as a repository secret. You can add both: Claude is tried first, Codex is the fallback, and each reviews the other's fixes. Change the order in `catalog/maintenance.json`.

   | Secret | Plan | Create it with |
   | --- | --- | --- |
   | `CLAUDE_CODE_OAUTH_TOKEN` | Claude Pro, Max, Team or Enterprise | `claude setup-token` (lasts one year) |
   | `CODEX_ACCESS_TOKEN` | ChatGPT Business or Enterprise | ChatGPT admin console, Access tokens |

   **ChatGPT Plus and Pro cannot run Codex here.** OpenAI [says not to use](https://learn.chatgpt.com/docs/auth/ci-cd-auth) a ChatGPT login (`auth.json`) in public repositories, and this one is public. Use the local command below instead. Metered API keys are never passed to an agent, so a run cannot create API charges.
2. Run **Check agent credentials**.
3. Run **Agent dependency repair** in `dry-run` mode. It runs the whole pipeline and writes the result to the job summary, without touching any pull request.
4. **Create two GitHub Apps** and install both only on the repositories in `catalog/maintenance.json`. They are separate so that the job holding your subscription never holds a key that can write. A run checks these settings first and names the one that is missing or malformed.

   | App | Repository permissions | Variable | Secret |
   | --- | --- | --- | --- |
   | Reader | read: Actions, Checks, Commit statuses, Contents, Pull requests, Dependabot alerts, Code scanning alerts | `AGENT_READER_APP_CLIENT_ID` | `AGENT_READER_APP_PRIVATE_KEY` |
   | Writer | write: Contents, Pull requests | `AGENT_APP_CLIENT_ID` | `AGENT_APP_PRIVATE_KEY` |

   Repair dry runs work without either, but failure logs may be missing. Security dry runs need the reader. Live mode needs both.
5. **Turn on schedules** with repository variables: `AGENT_REPAIR_MODE` and `AGENT_SECURITY_MODE` = `dry-run` or `live`, and `AGENT_CURATION` = `on`. Unset means off. `AGENT_CLAUDE_MODEL` and `AGENT_CODEX_MODEL` optionally pick a model.

## Dependency updates with Renovate

Renovate opens the update PRs; the repair agent only looks at the ones that fail. **You do not create a GitHub App for Renovate.** Install Mend's hosted [Renovate app](https://github.com/apps/renovate), choose *Only select repositories*, and select the ones listed in `catalog/maintenance.json`. Any other repository the app can see gets a "Configure Renovate" pull request. Installing it on *All repositories* instead starts it in [Silent mode](https://docs.renovatebot.com/mend-hosted/hosted-apps-config/), where it finds updates but opens nothing: switch the mode to Interactive in the [Mend dashboard](https://developer.mend.io). A private repository can use the preset too, but never add it to this repository: the catalogue, the audit report and the repair logs are public. Its PRs come from `renovate[bot]`, which `catalog/maintenance.json` already accepts. The apps in step 4 above are separate: they let this repository push fixes.

[`default.json`](../default.json) is a shared preset: weekly, five-day cooldown, one PR per ecosystem for minor and patch updates, separate majors. Container images from registries that publish no release dates, such as GHCR, skip the cooldown, because Renovate would otherwise hold them forever.

Renovate merges minor, patch, pin and digest updates itself once every check on the pull request has passed. No approval is involved, because no repository requires one. It leaves these to you:

- major updates
- a GitHub Action whose version stayed the same but whose commit changed, which is what a tampered tag looks like
- container images, which may be newer than the cooldown and which the checks often do not run
- the agent CLIs in `tools/package.json`, which run with a subscription credential
- a pull request with a failed check, no checks at all, or a commit from anyone else, such as the repair agent

To opt a repository out, set `"automerge": false` in a rule for all packages (`"matchPackageNames": ["*"]`) at the end of its `packageRules`.

Routine updates open on Mondays between midnight and 9 AM Melbourne time; security fixes open at any time. To get one sooner, tick it under "Awaiting Schedule" in the repository's *Dependency Dashboard* issue.

`restura` is the exception on merging: its `main` requires up-to-date branches, so Renovate only queues GitHub auto-merge there and restura's own merge lane keeps the pull request current.

To move another repository to it, delete `.github/dependabot.yml` and add `renovate.json`, carrying over any ignore rules:

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": ["github>dipjyotimetia/repo-index"]
}
```

Keep Dependabot *alerts* on, because Renovate reads them, and turn Dependabot *security updates* off to avoid duplicate PRs. Repositories still on Dependabot keep working with the repair agent. If you ever self-host Renovate with your own app, add that app's `name[bot]` login to `bot_accounts`.

## How a repair works

```mermaid
flowchart LR
  plan["plan<br/>public reads"] --> propose["propose<br/>subscription only"]
  propose --> verify["verify<br/>no credentials"]
  verify --> publish["publish<br/>write token, runs no project code"]
  publish --> human["target CI + human merge"]
```

- **plan** picks open Dependabot or Renovate PRs in allowlisted repositories whose checks have finished and failed. It skips archived repositories, merge conflicts, PRs that change no supported manifest, and commits already attempted.
- **propose** gives the agent the failure logs and a checkout it can edit. A second agent then reviews the patch, using the other provider when both are configured. A rejection or a high-risk rating stops the patch.
- **verify** refreshes lockfiles, then builds and tests. It has no secrets because it executes the updated dependency. Package downloads are tried three times. If the job stops before it can judge the fix, nothing is recorded and the next run tries again; this holds for dry runs and security fixes too.
- **publish** checks the patch again and creates one signed commit that GitHub refuses if the branch has moved. It then comments with the root cause. If there is no safe fix, only the diagnosis is posted.

Nothing is merged, approved or force-pushed. `scripts/patch_policy.py` discards any patch that touches CI, agent instructions or ownership files, changes executables, symlinks or binaries, deletes or shortens tests, adds a skip, build-tag or lint-suppression marker, edits a lockfile by hand, reverts the update, or exceeds the size limits. In a manifest, only dependency versions from the registry may change: scripts, tool settings, `replace` and git or URL sources are rejected. Changes to test runner configuration files are left to the reviewer and to you.

Limits, provider order and per-module `verify` commands live in `catalog/maintenance.json`. Defaults: 3 PRs per run, 2 attempts per PR, one agent at a time, 30 minutes per agent call. A dry run posts no comment, so it remembers a commit for about a week instead; use the `retry` input to repeat it sooner. An override replaces the default commands for one module, for example `go:.` or `npm:frontend`; use it where tests need a database or cluster.

| Ecosystem | Default checks |
| --- | --- |
| Go | build, vet, test |
| npm | `npm ci`, build, test, with the npm version pinned in `packageManager` if there is one |
| Bun | frozen install, then the typecheck, build and test scripts that exist |
| uv | `uv sync --frozen`, pytest |
| Gradle | compile main and test code |

## Security alerts

**Agent security fixes** checks open Dependabot and code scanning alerts in every repository in `catalog/maintenance.json`. It uses the same jobs, patch policy and limits as a repair, but opens a new pull request from the default branch. It needs the reader app even for a dry run, because alerts cannot be read without it.

- **One PR at a time** per repository and alert type. Dependabot alerts are grouped by module, code scanning alerts by rule, most severe first, up to 10 per PR.
- **Dependabot:** the agent edits manifests and any code the new version breaks. Then `go get`, `npm update` or `uv lock` upgrades what is left. The PR lists only alerts whose vulnerable version is gone from the lockfile. Alerts that an open Renovate or Dependabot PR already covers are skipped.
- **Code scanning:** the agent fixes the cause and a second agent checks it. The scanner is not rerun here, so check its result on the pull request. Suppression comments and scanner configuration changes are discarded.
- **Retries:** a group that already had a PR is not proposed again, even if you closed it. A group whose fix was rejected or failed its tests is retried after about a week, or at once with the `retry` input. If publishing fails, the new branch is removed again; a branch left by a cancelled run is reported and blocks that group until you delete it.

**Alerts are private, but this repository's logs and artifacts are public.** Runs print only repository, alert type and outcome, which still shows that a repository has an open alert. A dry run stops after the review and shows only whether a fix was found; build and test run only in live mode. In live mode a reviewed fix is a public artifact for one day, even if its tests then fail. To see details, use your own machine:

```bash
GH_TOKEN=$(gh auth token) python scripts/security.py list
```

```bash
GH_TOKEN=$(gh auth token) python scripts/security.py local --repo typhon --kind code-scanning
```

`UNKNOWN` in a run means the alerts could not be read. The result includes GitHub's answer: 404 usually means the repository was never scanned, 403 that the feature is off or the app lacks a permission. It does not mean there are none.

These alerts are left to you: workflow files, Dockerfiles and other protected or unsupported files, Gradle and Maven dependencies, and packages without a patched version.

## Run it locally

This uses your own `claude` or `codex` login, including ChatGPT Plus and Pro, and never publishes:

```bash
GH_TOKEN=$(gh auth token) python scripts/repair.py local --repo typhon --pr 12
```

The patch and report are saved to `repair-output/`. Add `--verify` to also run the build and tests; that executes the PR's code on your machine.

## Known limits

- **A pushed fix runs the target's CI as the app, not as Dependabot**, so GitHub's reduced Dependabot permissions no longer apply. Keep secrets out of `pull_request` workflows in allowlisted repositories.
- Dependabot and Renovate stop updating a PR once someone else has pushed to it. Close it or ask the bot to recreate it if the fix is unwanted.
- Docker, GitHub Actions and Compose updates are not repaired.
- Logs are read only from GitHub Actions. Other CI systems contribute their check name and annotations.
- A usage limit fails the run visibly and does not count as an attempt.
- Codex can run sandboxed, offline shell commands while it works; Claude gets file tools only. Output containing a credential is discarded before it is saved.

## Curation

The agent sees only a repository's public README, file list, languages and description. An entry is accepted only if its supporting quotes appear word for word in the README; technologies and documentation links absent from that evidence are dropped. Unclear repositories stay unreviewed. `featured` is never set by an agent. A run reviews at most five entries and lists any it left out. To re-review entries, run the workflow with their names, or locally:

```bash
REPO_INDEX_LOCAL_LOGIN=1 python scripts/curate.py propose --repos "typhon pubsub-emulator"
```

## Architecture animation

The README animation is made with [Archify](https://github.com/tt-a1i/archify) 3.4. When a flow changes, edit the diagrams or `architecture.story.json` in `docs/architecture/`, then run `scripts/render_architecture.sh <archify-checkout>`. It also makes the still image that the README shows. It needs Node, Chrome and ffmpeg.

## Public data

The refresh looks up only the repositories in `catalog/projects.json` and their latest stable GitHub release; it never lists or adds others. Transient errors are retried; remaining errors fail the run without rewriting the snapshot. A repository that was renamed, deleted or made private stops the refresh, and the error names it.

The README shows each repository's latest tag as a live badge from [shields.io](https://shields.io), so a new tag appears there without a refresh, once the badge and GitHub image caches expire. A project added to the catalogue gets its badge automatically. The site, `catalog.json` and `llms.txt` use the weekly release data.

The audit reports observed failures, pending or unknown, and no observed failure. It never declares a repository healthy, and reports contain no logs, PR text or secrets.

The site deploys from `main` with GitHub Pages set to *Source: GitHub Actions*. For the refresh and curation PRs, allow GitHub Actions to create pull requests in the repository settings. GitHub [holds the checks](https://github.blog/changelog/2026-06-11-bot-created-pull-requests-can-run-workflows-if-approved/) of a PR opened by `github-actions[bot]` until someone with write access approves them. `main` requires the `validate` check, so open the PR, approve its workflow run, then merge. Both workflows also validate and test before they open one.

A weekly refresh replaces its own older PR if that is still open, unless someone else has committed to it. A curation PR is never replaced: merge or close it first.
