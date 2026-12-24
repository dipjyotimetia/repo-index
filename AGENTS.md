# Repository index
- Edit catalog/projects.json for editorial metadata; generation has no runtime dependencies. Page wording lives in templates/.
- List only the repositories the owner chose, and only public, owned non-forks. Never add one on your own, and never add a private repository: everything here, Actions logs included, is public.
- Run `scripts/check.sh`: it validates, regenerates every page and runs all tests. After code or workflow changes also run `scripts/lint.sh`.
- Run `python scripts/discover.py` only to update public metadata. Never hand-edit generated outputs.
- Agents run on subscription credentials only, through `scripts/agent.py`. Never pass them a GitHub token or a metered API key.
- `scripts/pipeline.py` holds what the repair and security pipelines share. In agent workflows a job holds a subscription, runs project code, or holds a write token: never two of these. The job with the subscription reads through the reader app, never the app that can write. `scripts/patch_policy.py` decides what may be published; do not move its rules into a prompt.
- Cross-repo writes go only to allowlisted bot PRs through `repair.py publish`, or to new PRs in allowlisted repositories through `security.py publish`. Never merge, approve or force-push.
- Security alerts are private. In CI, `security.py` prints only repository, kind and outcome, and uploads a fix only when it is about to become a public PR.
- No credentials in logs. Maintenance reports are observation, not release gates.
