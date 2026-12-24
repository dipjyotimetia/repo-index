# Repository index
- Edit catalog/projects.yaml for editorial metadata; it is JSON syntax (valid YAML 1.2) so generation has no runtime dependencies.
- List only the repositories the owner chose, and only public, owned non-forks. Never add one on your own, and never add a private repository: everything here, Actions logs included, is public.
- Run `python scripts/validate.py`, `python scripts/generate.py`, `python -m unittest discover -s tests`, `node tests/filter.test.cjs`.
- Run `python scripts/discover.py` only to update public metadata. Never hand-edit generated outputs.
- Agents run on subscription credentials only, through `scripts/agent.py`. Never pass them a GitHub token or a metered API key.
- In agent workflows a job holds a subscription, runs project code, or holds a write token: never two of these. `scripts/patch_policy.py` decides what may be published; do not move its rules into a prompt.
- Cross-repo writes go only to allowlisted bot PRs through `repair.py publish`, or to new PRs in allowlisted repositories through `security.py publish`. Never merge, approve or force-push.
- Security alerts are private. In CI, `security.py` prints only repository, kind and outcome, and uploads a fix only when it is about to become a public PR.
- No credentials in logs. Maintenance reports are observation, not release gates.
