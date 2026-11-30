#!/usr/bin/env bash
# Quaywatch helper (runs on your Mac, not in the container):
# takes the NEWEST quaywatch-step*.zip from ~/Downloads, copies it into your git clone,
# commits with the text from COMMIT_MSG.txt (it is inside the zip and is removed before the commit) and pushes main.
#
#   one time:  cp ~/quaywatch-git/tools/push-latest.sh ~/qw-push.sh && chmod +x ~/qw-push.sh
#   every time: ~/qw-push.sh
#
# Optional: QW_REPO=/other/clone  QW_DOWNLOADS=/other/folder
set -euo pipefail

REPO="${QW_REPO:-$HOME/quaywatch-git}"
DL="${QW_DOWNLOADS:-$HOME/Downloads}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

[ -d "$REPO/.git" ] || { echo "$REPO is not a git clone of quaywatch."; exit 1; }
zip="$(ls -t "$DL"/quaywatch-step*.zip 2>/dev/null | head -n 1 || true)"
[ -n "$zip" ] || { echo "No quaywatch-step*.zip found in $DL."; exit 1; }
echo "Newest zip: $zip"

unzip -q "$zip" -d "$TMP"
src="$TMP/quaywatch"
[ -d "$src" ] || { echo "Unexpected zip layout (no quaywatch/ folder)."; exit 1; }
[ -s "$src/COMMIT_MSG.txt" ] || { echo "This zip has no COMMIT_MSG.txt - it is older than step 16d. Use the manual commands."; exit 1; }
msg="$(cat "$src/COMMIT_MSG.txt")"
rm -f "$src/COMMIT_MSG.txt"            # never ends up in the repository

rsync -a --delete --exclude .git "$src/" "$REPO/"
cd "$REPO"
git add -A
if git diff --cached --quiet; then
  echo "Nothing changed - the repository already has this version."
  exit 0
fi
echo "Version:  $(tr -d '[:space:]' < VERSION)"
echo "Message:  $msg"
git commit -q -m "$msg"
git push origin main
echo "Pushed. Build progress: https://github.com/rastaruud/quaywatch/actions"
