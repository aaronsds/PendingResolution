#!/bin/bash
# Runs the forecasting bot on this Mac with Ember's local brain + SearXNG.
# Started every 30 minutes by launchd (local/com.ember.metaculus-bot.plist).
#   run_local.sh            live: forecast on new tournament + MiniBench questions
#   run_local.sh test       practice run on the bot-testing-area tournament
#   run_local.sh dry        like test, but posts nothing
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
MODE="${1:-live}"
LOG_DIR="$HOME/Library/Logs/ember"; mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/metaculus-bot.log"
say() { echo "$(date '+%F %T') [$MODE] $*" >> "$LOG"; }

# 1. Pick up any code changes pushed to GitHub (only the new commits travel).
git pull --ff-only --quiet >> "$LOG" 2>&1 || say "git pull failed; running the copy on disk"

# 2. Token from the macOS Keychain (never stored in a file).
METACULUS_TOKEN="$(security find-generic-password -s metaculus-bot-token -w 2>/dev/null)"
if [ -z "$METACULUS_TOKEN" ]; then say "no Keychain item metaculus-bot-token; run local/install.sh"; exit 1; fi
export METACULUS_TOKEN BOT_BACKEND=ember
# Yes/no calibration (2026-12-27): fitted +0.46 log-odds on 31 resolved questions;
# we use half, because lessons.md pushes the same way. Re-fit with tools/calibrate.py.
export BOT_LOGIT_SHIFT="${BOT_LOGIT_SHIFT:-0.23}"
# Betting markets and the people map (2026-12-28): replays had too few matches to judge,
# so they run live and get scored as questions resolve (~/AI/pendingresolution-data/live_extras.jsonl).
# The critic pass stays off: it made the replay worse (-0.43 vs -0.36).
export BOT_MARKETS="${BOT_MARKETS:-on}" BOT_PEOPLE="${BOT_PEOPLE:-on}"
# Telegram/news-feed posts as unverified leads (2027-01-02); also logged to live_extras.jsonl.
export BOT_SOCIAL="${BOT_SOCIAL:-on}"

# 3. Nothing to do? Stop before touching Ember (one small HTTP call).
if [ "$MODE" = "live" ]; then
  GATE_OUT="$(mktemp)"
  say "pre-check: $(GITHUB_OUTPUT="$GATE_OUT" /usr/bin/python3 gate.py 2>&1 | tr '\n' ' ')"
  # Safety net: every 6 hours run the full bot anyway, in case the pre-check
  # ever misjudges (the bot itself still skips questions it has answered).
  if [ $(( 10#$(date +%H) % 6 )) -eq 0 ] && [ "$(date +%M)" -lt 30 ]; then echo "run=true" >> "$GATE_OUT"; fi
  if ! grep -q "run=true" "$GATE_OUT"; then rm -f "$GATE_OUT"; exit 0; fi
  rm -f "$GATE_OUT"
fi

# 4. Is Ember's brain up? If not, skip quietly; the next run tries again.
if ! curl -sf -m 10 http://127.0.0.1:31339/v1/models > /dev/null; then
  say "Ember's brain isn't answering on 31339; skipping this run"
  exit 0
fi

# One bot run at a time (a manual test and the 30-minute job could overlap).
LOCK="$HOME/Library/Caches/metaculus-bot.lock"
find "$LOCK" -maxdepth 0 -mmin +240 -exec rmdir {} \; 2>/dev/null  # stale after a hard kill
# A lock whose owner (pid file) is gone was left by a killed run or replay: clear it.
if [ -f "$LOCK/pid" ] && ! kill -0 "$(cat "$LOCK/pid" 2>/dev/null)" 2>/dev/null; then
  rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null && say "cleared a lock left by a stopped process"
fi
if ! mkdir "$LOCK" 2>/dev/null; then say "another run is still going; skipping"; exit 0; fi
echo $$ > "$LOCK/pid"
trap 'rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null' EXIT

# 5. Forecast. caffeinate -i keeps the Mac from idling to sleep mid-run and
#    ends with the run (no display assertion, so the screen still locks).
case "$MODE" in
  live) ARGS="--mode tournament" ;;
  # Practice runs: 1 forecast per question instead of 5, so they finish faster.
  test) ARGS="--mode test_questions"; export BOT_PREDICTIONS=1 ;;
  dry)  ARGS="--mode test_questions"; export BOT_PREDICTIONS=1 BOT_PUBLISH=false ;;
  *) echo "usage: $0 [live|test|dry]"; exit 2 ;;
esac
OUT="$(mktemp)"
say "starting"
caffeinate -i uv run --frozen --quiet python main.py $ARGS > "$OUT" 2>&1
STATUS=$?
cat "$OUT" >> "$LOG"
say "finished with exit code $STATUS"

# 6. Tell the phone what happened (only when something did). Counted from the
#    log, because the template skips its summary banner when any question fails.
POSTED=$(grep -c "Posted prediction on question" "$OUT")
FAILED=$(grep -o "Error while processing question url: '[^']*'" "$OUT" | sort -u | sed "s/.*url: '//; s/'$//")
NFAILED=$(printf "%s" "$FAILED" | grep -c . )
SUMMARY=""
[ "$POSTED" -gt 0 ] && SUMMARY="Posted $POSTED forecast(s) [$MODE]."
[ "$NFAILED" -gt 0 ] && SUMMARY="$SUMMARY $NFAILED question(s) failed: $(echo $FAILED)"
[ -z "$SUMMARY" ] && [ $STATUS -ne 0 ] && SUMMARY="Bot run failed (exit $STATUS). See ~/Library/Logs/ember/metaculus-bot.log"
[ -n "$SUMMARY" ] && /usr/bin/python3 local/notify.py "${SUMMARY:0:1500}" >> "$LOG" 2>&1
rm -f "$OUT"
exit $STATUS
