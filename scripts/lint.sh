#!/usr/bin/env bash
# Lint workflows, shell scripts and Python. Install the tools with: pip install -r tools/requirements.txt
set -euo pipefail
cd "$(dirname "$0")/.."
actionlint
shellcheck scripts/*.sh
ruff check scripts tests
ruff format --check scripts tests
