"""Replay the critic pass on our resolved yes/no questions, leak-free, on Ember.

Inputs are only what existed at forecast time: the question text and the comment
we posted then (research summary + each forecaster's reasoning). Ember's training
predates these questions. Calls Ember one request at a time.

Run on 0xFF:  python3 tools/replay_critic.py [--limit N]
Writes ~/AI/pendingresolution-data/critic_replay.jsonl (resumable) and prints scores.
"""

import json
import math
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import critic  # noqa: E402

DATA = os.path.expanduser("~/AI/pendingresolution-data")
IN = os.path.join(DATA, "resolved.jsonl")
MARKETS = "--markets" in sys.argv
PEOPLE = "--people" in sys.argv
OUT = os.path.join(DATA, "critic_markets_replay.jsonl" if MARKETS else
                   "critic_people_replay.jsonl" if PEOPLE else "critic_replay.jsonl")
BRAIN = os.getenv("EMBER_BRAIN_URL", "http://127.0.0.1:31339/v1/chat/completions")
MODEL = os.getenv("EMBER_BRAIN_MODEL", "mlx-community/Qwen3.5-122B-A10B-4bit")


LAST = {}
LOCK = os.path.expanduser("~/Library/Caches/metaculus-bot.lock")


def ember(prompt: str, thinking: bool = True) -> str:
    """Take the live bot's run lock around each call, so Ember never gets two
    requests at once (the live bot skips a turn and retries in 30 minutes)."""
    _wait_for_live_bot()
    pid_file = os.path.join(LOCK, "pid")
    while True:
        try:
            os.mkdir(LOCK)
            with open(pid_file, "w") as f:
                f.write(str(os.getpid()))
            break
        except FileExistsError:
            _clear_dead_lock(pid_file)
            time.sleep(60)
    try:
        return _ember(prompt, thinking)
    finally:
        try:
            os.remove(pid_file)
        except OSError:
            pass
        os.rmdir(LOCK)


def _clear_dead_lock(pid_file):
    """Remove a lock whose owner process is gone (a killed run or replay)."""
    try:
        pid = int(open(pid_file).read().strip())
        os.kill(pid, 0)
    except ProcessLookupError:
        try:
            os.remove(pid_file)
            os.rmdir(LOCK)
        except OSError:
            pass
    except (OSError, ValueError):
        pass  # no pid file (an older run) or no permission: leave it


def _wait_for_live_bot():
    """Live forecasts come first: while any open tournament question still lacks
    our forecast, leave Ember to the bot (it runs every 30 minutes)."""
    if not os.getenv("METACULUS_TOKEN"):
        return
    import gate  # repo root is on sys.path
    while True:
        try:
            missing = [m for t in ("33121", "minibench") for m in gate.unforecasted_open_questions(t, os.environ["METACULUS_TOKEN"])]
        except Exception:
            return
        if not missing:
            return
        print(f"live questions waiting ({len(missing)}); pausing the replay 10 min", flush=True)
        time.sleep(600)


def _ember(prompt: str, thinking: bool = True) -> str:
    body = json.dumps({
        "model": MODEL, "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.6 if thinking else 0.2, "max_tokens": 12288 if thinking else 2048,
        "chat_template_kwargs": {"enable_thinking": thinking},
    }).encode()
    req = urllib.request.Request(BRAIN, data=body, headers={"Content-Type": "application/json",
                                                             "Authorization": "Bearer local"})
    with urllib.request.urlopen(req, timeout=1500) as r:
        choice = json.load(r)["choices"][0]
    msg = choice.get("message") or {}
    LAST["finish_reason"] = choice.get("finish_reason")
    # Thinking first, answer last, so the last "Probability:" is the final answer.
    return (msg.get("reasoning_content") or "") + "\n" + (msg.get("content") or "")


def _ts(s):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def ls(p, y):
    p = min(max(p, 0.001), 0.999)
    return math.log2(p if y else 1 - p) + 1


def main():
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10**9
    done = {}
    if os.path.exists(OUT):
        for line in open(OUT, encoding="utf-8"):
            r = json.loads(line)
            if r.get("critic") is not None:
                done[r["question_id"]] = r
    todo = []
    for line in open(IN, encoding="utf-8"):
        r = json.loads(line)
        vals = (r.get("forecast") or {}).get("forecast_values") or []
        if r["type"] == "binary" and len(vals) == 2 and r.get("comment") and r["question_id"] not in done:
            todo.append(r)
    for r in todo[:limit]:
        posted = r["forecast"]["forecast_values"][1]
        team = [float(x) / 100 for x in re.findall(r"Probability:\s*\**\s*([0-9]+(?:\.[0-9]+)?)\s*%", r["comment"])] or [posted]
        details = f"{r.get('description') or ''}\n\nResolution criteria: {r.get('resolution_criteria') or ''}\n\n{r.get('fine_print') or ''}"
        # Present the forecast date as "today" so the critic reasons from that point in time.
        prompt = critic.critic_prompt(r["title"], details, r["comment"], team)
        if MARKETS:
            from integrations.markets import market_brief
            at = r.get("forecast_time")
            at = at if isinstance(at, (int, float)) else _ts(at)
            try:
                block = market_brief(r["title"], at=at) if at else ""
            except Exception as e:
                block = ""
                print(f"market lookup failed on {r['question_id']}: {e}")
            if not block:
                print(f"{r['question_id']}: no matching market; skipped")
                continue
            prompt = prompt.replace("Their probabilities of Yes:", block + "\n\nTheir probabilities of Yes:")
        if PEOPLE:
            import asyncio
            from research_desk.people import people_brief

            def quick(p):  # the map step uses Ember with thinking off, like the live desk
                return ember(p, thinking=False)

            async def ask(p):
                return await asyncio.to_thread(quick, p)
            try:
                block, rec_p = asyncio.run(people_brief(ask, r["title"], details, cutoff=r.get("forecast_time"),
                                                         key=f"replay-{r['question_id']}"))
            except Exception as e:
                block, rec_p = "", {}
                print(f"people map failed on {r['question_id']}: {e}")
            if not rec_p.get("few_deciders"):
                print(f"{r['question_id']}: not a few-decider question; skipped")
                continue
            if not block or "No relevant posts" in block:
                print(f"{r['question_id']}: few-decider, but no dated posts on verified accounts; skipped")
                continue
            prompt = prompt.replace("Their probabilities of Yes:", block + "\n\nTheir probabilities of Yes:")
        ft = r.get("forecast_time")
        if isinstance(ft, (int, float)):
            from datetime import datetime, timezone
            day = datetime.fromtimestamp(ft, timezone.utc).strftime("%Y-%m-%d")
        else:
            day = (ft or "")[:10]
        if day:
            prompt = re.sub(r"Today is \d{4}-\d\d-\d\d\.", f"Today is {day}.", prompt)
        t0 = time.time()
        try:
            text = ember(prompt)
        except Exception as e:
            print(f"Ember failed on {r['question_id']}: {e}")
            continue
        c = critic.parse_probability(text)
        finish = LAST.get("finish_reason")
        if c is None:  # same fallback as the live bot: one retry with thinking off
            try:
                text2 = ember(prompt, thinking=False)
                c = critic.parse_probability(text2)
                text += "\n[RETRY WITHOUT THINKING]\n" + text2
            except Exception as e:
                print(f"retry failed on {r['question_id']}: {e}")
        rec = {"question_id": r["question_id"], "title": r["title"], "posted": posted, "team": team,
               "critic": c, "yes": str(r["resolution"]).lower() == "yes", "minutes": round((time.time() - t0) / 60, 1),
               "finish_reason": finish, "tail": text[-3000:]}
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        done[r["question_id"]] = rec
        print(f"{r['question_id']}: posted {posted:.0%} critic {c if c is None else f'{c:.0%}'} "
              f"outcome {'Yes' if rec['yes'] else 'No'} ({rec['minutes']} min)", flush=True)
    rows = [r for r in done.values() if r["critic"] is not None]
    if not rows:
        return
    clip = lambda p: max(0.03, min(0.97, p))
    for name, f in (("posted", lambda r: r["posted"]),
                    ("critic only", lambda r: clip(r["critic"])),
                    ("mean of posted and critic", lambda r: (r["posted"] + clip(r["critic"])) / 2)):
        s = [ls(f(r), r["yes"]) for r in rows]
        right = sum((f(r) > 0.5) == r["yes"] for r in rows)
        print(f"{name:28s} avg log score {sum(s)/len(s):+.3f}, right side {right}/{len(rows)}")
    print(f"average critic time {sum(r['minutes'] for r in rows)/len(rows):.1f} min; "
          f"{len(done) - len(rows)} with no parsable answer")


if __name__ == "__main__":
    main()
