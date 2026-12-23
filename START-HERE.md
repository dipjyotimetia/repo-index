# Start here
1. Create a public GitHub repository named `dipjyotimetia/repo-index` and upload these files.
2. Run locally: `python scripts/validate.py && python scripts/generate.py && python -m unittest discover -s tests`. Optional: `node tests/filter.test.cjs`.
3. Open docs/index.html in a browser or serve docs with `python -m http.server --directory docs 8080`.
4. GitHub Settings → Pages → Source: GitHub Actions; run Deploy catalogue.
5. In Actions settings, permit GitHub Actions to create pull requests if appropriate. Dispatch Refresh public catalogue and review its PR. The default token is limited to repo-index for writes; catalogue and maintenance API reads are public. The initial release status is explicitly unknown due to API rate limits.
6. Dispatch Read-only maintenance audit to inspect artifact results; verify cross-repo reads work in the runner. Unknowns and permission failures must not be interpreted as passes.
7. Add the catalogue link to the GitHub profile and portfolio in separate reviewed changes.
 
Agent repair and curation are off until you add a subscription secret. See [docs/maintenance.md](docs/maintenance.md#set-up-the-agents).
