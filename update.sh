#!/usr/bin/env bash
set -e

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

MSG="${1:-Update SpacedDSA daemon}"

echo "==> Running unit tests..."
python3 -m unittest discover -s tests -v

echo "==> Staging and committing changes..."
git add -A
if git diff --cached --quiet; then
  echo "No new changes to commit."
else
  git commit -m "$MSG"
fi

echo "==> Pushing to GitHub..."
git push origin master

if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet spaced-dsa-serve.service 2>/dev/null; then
  echo "==> Restarting spaced-dsa-serve.service..."
  systemctl --user restart spaced-dsa-serve.service
fi

echo "==> Update complete!"
