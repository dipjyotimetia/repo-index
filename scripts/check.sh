#!/usr/bin/env bash
# Validate the catalogue, regenerate every page and run all tests. Needs Python 3.11+ and Node.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/validate.py
python3 scripts/generate.py
python3 -m unittest discover -s tests
node tests/filter.test.cjs
