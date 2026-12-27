"""Export our resolved forecasts for offline replay (no LLM, stdlib only).

Writes one JSON line per resolved question we forecast, with the outcome, our
last forecast, its time, our peer score if Metaculus gives it, and the text of
the comment we posted (which holds the research and reasoning as they were at
forecast time, so replays don't see pages published after the question closed).

Output goes OUTSIDE the public repo by default: ~/AI/pendingresolution-data/resolved.jsonl
Run:  METACULUS_TOKEN=$(security find-generic-password -s metaculus-bot-token -w) \
      python3 tools/export_resolved.py 33121 33228 bot-testing-area
"""

import json
import os
import sys
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import postmortem as pm  # noqa: E402

OUT = os.path.expanduser(os.getenv("EXPORT_PATH", "~/AI/pendingresolution-data/resolved.jsonl"))


def iso(value):
    """Metaculus gives forecast times as Unix seconds; store them as ISO text."""
    from datetime import datetime, timezone
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return value


def my_comment(post_id: int, user_id: int) -> str:
    for attempt in range(4):
        try:
            page = pm.get("/comments/", post=post_id, author=user_id, limit=5)
            break
        except urllib.error.HTTPError as e:
            if e.code != 429:
                return ""
            time.sleep(15 * (attempt + 1))
    else:
        return ""
    results = page.get("results", page if isinstance(page, list) else [])
    return max((c.get("text", "") for c in results), key=len, default="")


def main() -> None:
    tournaments = sys.argv[1:] or ["33121", "minibench", "bot-testing-area"]
    me = pm.get("/users/me/")["id"]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    n = 0
    with open(OUT, "w", encoding="utf-8") as out:
        for t in tournaments:
            for post in pm.resolved_posts(t):
                for q in pm.questions_of(post):
                    f = pm.last_forecast(q)
                    if f is None or q.get("resolution") in (None, "annulled", "ambiguous"):
                        continue
                    mine = q.get("my_forecasts") or {}
                    rec = {
                        "tournament": t, "post_id": post["id"], "question_id": q.get("id"),
                        "title": q.get("title") or post.get("title"), "type": q.get("type"),
                        "options": q.get("options"), "scaling": q.get("scaling"),
                        "open_time": q.get("open_time"), "close_time": q.get("actual_close_time") or q.get("scheduled_close_time"),
                        "resolution": q.get("resolution"),
                        "description": q.get("description"), "resolution_criteria": q.get("resolution_criteria"),
                        "fine_print": q.get("fine_print"),
                        "forecast_time": iso(f.get("start_time")), "forecast": f,
                        "score_data": mine.get("score_data"),
                        "comment": my_comment(post["id"], me),
                    }
                    out.write(json.dumps(rec) + "\n")
                    n += 1
                    time.sleep(1.3)
    print(f"wrote {n} records to {OUT}")


if __name__ == "__main__":
    main()
