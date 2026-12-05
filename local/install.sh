#!/bin/bash
# One-time setup of the forecasting bot on this Mac. Safe to run again.
#   curl -fsSL https://raw.githubusercontent.com/aaronsds/PendingResolution/main/local/install.sh | bash
# or, from a clone:  bash local/install.sh
set -euo pipefail
REPO="$HOME/AI/pendingresolution"
LABEL="com.ember.metaculus-bot"
mkdir -p "$HOME/AI" "$HOME/Library/Logs/ember"

echo "1/5  Code: $REPO"
if [ -d "$REPO/.git" ]; then git -C "$REPO" pull --ff-only --quiet
else git clone --quiet https://github.com/aaronsds/PendingResolution "$REPO"; fi

echo "2/5  uv (Python package runner)"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv > /dev/null; then
  if command -v brew > /dev/null; then brew install uv; else curl -LsSf https://astral.sh/uv/install.sh | sh; fi
fi
(cd "$REPO" && uv sync --locked --quiet)

echo "3/5  Metaculus bot token -> macOS Keychain (item: metaculus-bot-token)"
if security find-generic-password -s metaculus-bot-token > /dev/null 2>&1; then
  echo "     already there (delete it in Keychain Access to replace it)"
else
  echo "     Paste the token from Apple Passwords ('Metaculus bot token') when asked, twice."
  echo "     Nothing shows while you paste; that's normal."
  security add-generic-password -U -s metaculus-bot-token -a "$USER" -T /usr/bin/security -w < /dev/tty
fi

echo "4/5  Schedule (launchd, every 30 min)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
sed -e "s#@REPO@#$REPO#g" -e "s#@HOME@#$HOME#g" "$REPO/local/$LABEL.plist" > "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2> /dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "5/5  Practice run on the bot-testing-area (a few minutes; Ember does the thinking)"
bash "$REPO/local/run_local.sh" test && echo "Done. Log: ~/Library/Logs/ember/metaculus-bot.log"
