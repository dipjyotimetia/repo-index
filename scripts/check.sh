#!/usr/bin/env bash
# Validate the catalogue, regenerate every page and run all tests. Needs Python 3.11+ and Node.
# With --clean, also fail if regenerating changed a file that should have been committed.
set -euo pipefail
cd "$(dirname "$0")/.."
step=start
report() {
  code=$?
  if [ "$code" -ne 0 ]; then echo "Failed: $step" >&2; fi
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    if [ "$code" -eq 0 ]; then echo "All checks passed."; else printf '## Check failed\n\n%s\n' "$step"; fi >> "$GITHUB_STEP_SUMMARY"
  fi
}
trap report EXIT
step="The catalogue is not valid. The log names the project and field."
python3 scripts/validate.py
step="The pages could not be generated."
python3 scripts/generate.py
step="A Python test failed."
# The tests use their own outputs, so they must not write to this run's summary.
env -u GITHUB_ACTIONS -u GITHUB_OUTPUT -u GITHUB_STEP_SUMMARY python3 -m unittest discover -s tests
step="A website filter test failed."
node tests/filter.test.cjs
if [ "${1:-}" = --clean ]; then
  step="Generated pages are out of date. Run scripts/check.sh and commit the result."
  git status --short
  test -z "$(git status --porcelain)"
fi
