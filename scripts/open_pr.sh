#!/usr/bin/env bash
# Open a review PR for regenerated catalogue files: open_pr.sh <branch-prefix> <title> <body-file> [replace]
# With "replace", an older open PR that only this workflow has committed to is closed in favour of the new one.
set -euo pipefail
prefix=$1 title=$2 body=$3 mode=${4:-}
files=(catalog/projects.json catalog/snapshot.json README.md docs/catalog.json docs/index.html docs/llms.txt)
bot='41898282+github-actions[bot]@users.noreply.github.com'
say() {
  echo "$1"
  printf '## %s\n\n%s\n' "$title" "$1" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
}
if [ -z "$(git status --porcelain)" ]; then say "Nothing changed, so no pull request is needed."; exit 0; fi
# Separate assignment: a failed lookup must stop here, not count as "no open pull request".
open=$(gh pr list --state open --limit 200 --json number,headRefName,url,isCrossRepository \
  --jq ".[] | select((.isCrossRepository | not) and (.headRefName | startswith(\"$prefix/\"))) | [.number, .headRefName, .url] | @tsv")
git add "${files[@]}"
old=
if [ -n "$open" ]; then
  IFS=$'\t' read -r old old_branch url <<< "$open"
  git fetch -q --depth 1 origin "refs/heads/$old_branch"
  if git diff --cached --quiet FETCH_HEAD -- "${files[@]}"; then say "[Pull request #$old]($url) already has these changes; review it."; exit 0; fi
  authors=$(gh pr view "$old" --json commits --jq '[.commits[].authors[].email] | unique | join(" ")')
  if [ "$mode" != replace ] || [ "$authors" != "$bot" ]; then
    say "[Pull request #$old]($url) is still open. Merge or close it, then run this again to get the newer changes."
    exit 0
  fi
fi
branch="$prefix/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
git switch -c "$branch"
git config user.name 'github-actions[bot]'
git config user.email "$bot"
git commit -m "$title"
git push origin "HEAD:refs/heads/$branch"
new=$(gh pr create --base main --head "$branch" --title "$title" --body-file "$body")
if [ -n "$old" ]; then gh pr close "$old" --comment "Replaced by $new, which has newer data." --delete-branch; fi
say "Opened $new. Approve its workflow run on the pull request so that the required \`validate\` check can start."
