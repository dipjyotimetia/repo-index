# Contributing

You need Python 3.11 or later and Node. The scripts have no other dependencies.

## Edit a project

1. Change its entry in `catalog/projects.json`. Check claims against the project's README or documentation; a specification is not an implemented feature.
2. Run `scripts/check.sh`. It validates the catalogue, regenerates the pages and runs the tests. An error names the project and the field.
3. Review the diff, including the generated `README.md` and `docs/` files, and open a pull request.

## Add a project

Only the owner adds projects, and only public repositories that are not forks. Nothing is added automatically.

1. Add an entry to `catalog/projects.json`.
2. Add the name to `repositories` in `catalog/maintenance.json` if the audit and the agents should cover it.
3. Run `python scripts/discover.py` to fetch its public metadata. Set `GH_TOKEN` if GitHub limits your requests.
4. Run `scripts/check.sh`, review the diff and open a pull request.

Archived projects stay listed with an archived label.

## Change the pages or the code

- Page wording lives in `templates/`. Never edit the generated `README.md`, `docs/index.html`, `docs/llms.txt` or `docs/catalog.json`.
- Before you push code or workflow changes, run the linters that CI runs:

  ```bash
  pip install -r tools/requirements.txt
  scripts/lint.sh
  ```

  `ruff format scripts tests` fixes the formatting.
- Workflow summaries and logs are public. For security alerts, print only the repository, alert type and outcome.
