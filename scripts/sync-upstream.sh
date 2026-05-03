#!/usr/bin/env bash
# sync-upstream.sh — fast-forward `main` from upstream/main and mirror to your fork.
#
# Refuses to run if `main` has diverged from upstream/main (you've committed
# directly to main — don't do that). Refuses to run with a dirty working tree.
#
# Run before starting new feature work, or weekly. After running, rebase any
# active feature branches onto the new main:
#
#   git checkout feat/your-thing
#   git rebase main
#   git push --force-with-lease origin feat/your-thing

set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"

# 1. Sanity: clean working tree
if ! git diff-index --quiet HEAD --; then
    echo "ERROR: working tree has uncommitted changes. Commit or stash first." >&2
    exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "ERROR: index has staged changes. Commit or reset first." >&2
    exit 1
fi

# 2. Sanity: upstream remote configured
if ! git remote get-url upstream >/dev/null 2>&1; then
    echo "ERROR: 'upstream' remote not configured. Run:" >&2
    echo "  git remote add upstream https://github.com/TauricResearch/TradingAgents.git" >&2
    echo "  git remote set-url --push upstream DISABLE" >&2
    exit 1
fi

# 3. Remember current branch and switch to main
current_branch="$(git rev-parse --abbrev-ref HEAD)"
echo "→ Current branch: $current_branch"
echo "→ Fetching upstream..."
git fetch upstream --tags

git checkout main

# 4. Verify main can fast-forward (refuse if diverged)
local_main="$(git rev-parse main)"
upstream_main="$(git rev-parse upstream/main)"
merge_base="$(git merge-base main upstream/main)"

if [ "$local_main" = "$upstream_main" ]; then
    echo "✓ main is already up to date with upstream/main."
elif [ "$merge_base" = "$local_main" ]; then
    echo "→ Fast-forwarding main: $local_main → $upstream_main"
    git merge --ff-only upstream/main
else
    echo "ERROR: main has diverged from upstream/main." >&2
    echo "       Local main has commits not in upstream — refusing to overwrite." >&2
    echo "       Move those commits to a feature branch and reset main:" >&2
    echo "         git branch feat/rescue main" >&2
    echo "         git reset --hard upstream/main" >&2
    git checkout "$current_branch"
    exit 1
fi

# 5. Push the fast-forwarded main to your fork
echo "→ Pushing main to origin (your fork)..."
git push origin main

# 6. Restore original branch
if [ "$current_branch" != "main" ]; then
    git checkout "$current_branch"
    echo
    echo "→ Back on $current_branch."
    echo "  If main moved, rebase this branch onto it:"
    echo "    git rebase main"
    echo "    git push --force-with-lease origin $current_branch"
fi

echo "Done."
