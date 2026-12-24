#!/usr/bin/env bash
# Open a review PR for regenerated catalogue files: open_pr.sh <branch-prefix> <title> <body-file>
set -euo pipefail
prefix=$1 title=$2 body=$3
if [ -z "$(git status --porcelain)" ]; then echo "Nothing changed."; exit 0; fi
# Separate assignment: a failed lookup must stop here, not count as "no open pull request".
open=$(gh pr list --state open --limit 200 --json headRefName --jq ".[].headRefName")
if grep -q "^$prefix/" <<< "$open"; then
  echo "::notice::An open $prefix pull request already exists; review it first."
  exit 0
fi
branch="$prefix/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
git switch -c "$branch"
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git add catalog/projects.json catalog/snapshot.json README.md docs/catalog.json docs/index.html docs/llms.txt
git commit -m "$title"
git push origin "HEAD:refs/heads/$branch"
gh pr create --base main --head "$branch" --title "$title" --body-file "$body"
