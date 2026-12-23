# Repository index
- Edit catalog/projects.yaml for editorial metadata; it is JSON syntax (valid YAML 1.2) so generation has no runtime dependencies.
- Public owned non-forks only. Exclude infrastructure and never discover private repos.
- Run `python scripts/validate.py`, `python scripts/generate.py`, `python -m unittest discover -s tests`, `node tests/filter.test.cjs`.
- Run `python scripts/discover.py` only to update public metadata. Never hand-edit generated outputs.
- Agents run on subscription credentials only, through `scripts/agent.py`. Never pass them a GitHub token or a metered API key.
- In agent workflows a job holds a subscription, runs project code, or holds a write token: never two of these. `scripts/patch_policy.py` decides what may be published; do not move its rules into a prompt.
- Cross-repo writes go only to allowlisted bot PRs through `repair.py publish`. Never merge, approve or force-push.
- No credentials in logs. Maintenance reports are observation, not release gates.
