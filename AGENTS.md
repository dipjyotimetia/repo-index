# Repository index
- Edit catalog/projects.yaml for editorial metadata; it is JSON syntax (valid YAML 1.2) so generation has no runtime dependencies.
- Public owned non-forks only. Exclude infrastructure and never discover private repos.
- Run `python scripts/validate.py`, `python scripts/generate.py`, `python -m unittest discover -s tests`.
- Run `python scripts/discover.py` only to update public metadata. Never hand-edit generated outputs.
- No automatic model calls, cross-repo writes, merges, or credentials in logs. Maintenance reports are observation, not release gates.
