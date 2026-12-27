"""Post-mortem of the bot's own resolved questions (standard library only, no LLM).

For every resolved question in the given tournaments that this bot account
forecast, prints the outcome next to our last forecast, then slices the results
the way the Summer 2026 bot makers recommended: binary by outcome (are we too
quick to say Yes?), and numeric by whether the outcome landed inside our range
(are our ranges too narrow or too wide?).

Run on the Mac:  METACULUS_TOKEN=$(security find-generic-password -s metaculus-bot-token -w) \
                 python3 tools/postmortem.py [tournament ...]
Default tournaments: 33121 (Fall 2026), minibench, bot-testing-area. Writes a
Markdown report to stdout; add lessons by hand to research_desk/lessons.md.
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.getenv("METACULUS_API_BASE_URL", "https://www.metaculus.com/api")
TOURNAMENTS = sys.argv[1:] or ["33121", "minibench", "bot-testing-area"]
TOKEN = os.getenv("METACULUS_TOKEN", "")


def get(path: str, **params) -> dict:
    url = f"{API}{path}?{urllib.parse.urlencode(params)}" if params else f"{API}{path}"
    req = urllib.request.Request(url, headers={"Authorization": f"Token {TOKEN}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def resolved_posts(tournament: str):
    """Resolved posts with full detail. The list endpoint leaves out outcomes and
    our forecasts, so list ids first, then fetch each post (rate-limited)."""
    ids, offset = [], 0
    while True:
        page = get("/posts/", tournaments=tournament, statuses="resolved",
                   limit=100, offset=offset)
        results = page.get("results", [])
        ids += [p["id"] for p in results]
        if not results or not page.get("next") or len(results) < 100:
            break
        offset += 100
        time.sleep(2)
    for post_id in ids:
        for attempt in range(4):
            try:
                yield get(f"/posts/{post_id}/")
                break
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    raise
                time.sleep(15 * (attempt + 1))
        time.sleep(1.3)  # Metaculus allows about 8 requests per 10 seconds


def questions_of(post: dict):
    if post.get("group_of_questions"):
        return post["group_of_questions"]["questions"]
    return [post["question"]] if post.get("question") else []


def last_forecast(q: dict) -> dict | None:
    mine = q.get("my_forecasts") or {}
    if mine.get("latest"):
        return mine["latest"]
    hist = mine.get("history") or []
    return hist[-1] if hist else None


def row(post: dict, q: dict) -> dict | None:
    f = last_forecast(q)
    res = q.get("resolution")
    if f is None or res in (None, "annulled", "ambiguous"):
        return None
    out = {"id": post["id"], "title": (q.get("title") or post.get("title", ""))[:80],
           "type": q.get("type"), "resolution": res}
    vals = f.get("forecast_values") or []
    if q.get("type") == "binary" and len(vals) == 2:
        p = vals[1]
        yes = str(res).lower() == "yes"
        out.update(p=p, yes=yes, log_score=math.log2(p if yes else 1 - p) + 1)
    elif q.get("type") in ("numeric", "discrete", "date"):
        lo = (f.get("interval_lower_bounds") or [None])[0]
        hi = (f.get("interval_upper_bounds") or [None])[0]
        mid = (f.get("centers") or [None])[0]
        out.update(q1=lo, median=mid, q3=hi)
        # Our quartiles are on Metaculus's 0-1 internal scale; place the outcome there too.
        scaling = q.get("scaling") or {}
        try:
            x = float(res)
            a, b = float(scaling["range_min"]), float(scaling["range_max"])
            if scaling.get("zero_point") is None:
                out["outcome_scaled"] = (x - a) / (b - a)
        except (TypeError, ValueError, KeyError):
            pass
        if str(res) in ("above_upper_bound", "below_lower_bound"):
            out["outcome_scaled"] = 1.01 if str(res) == "above_upper_bound" else -0.01
        if "outcome_scaled" in out and lo is not None and hi is not None:
            out["inside_iqr"] = lo <= out["outcome_scaled"] <= hi
    elif q.get("type") == "multiple_choice":
        opts = q.get("options") or []
        if res in opts and len(vals) == len(opts):
            out["p"] = vals[opts.index(res)]
    return out


def main() -> None:
    rows = []
    for t in TOURNAMENTS:
        try:
            for post in resolved_posts(t):
                for q in questions_of(post):
                    r = row(post, q)
                    if r:
                        r["tournament"] = t
                        rows.append(r)
        except Exception as e:
            print(f"> could not read {t}: {e}")
    print(f"# Post-mortem: {len(rows)} resolved question(s) we forecast\n")
    binary = [r for r in rows if "log_score" in r]
    if binary:
        print("## Binary")
        for label, group in (("resolved Yes", [r for r in binary if r["yes"]]),
                             ("resolved No", [r for r in binary if not r["yes"]])):
            if group:
                avg_p = sum(r["p"] for r in group) / len(group)
                avg_s = sum(r["log_score"] for r in group) / len(group)
                print(f"- {label}: {len(group)} q, our average P(Yes) {avg_p:.0%}, "
                      f"average log score {avg_s:+.2f} (0 = coin flip)")
        print()
    numeric = [r for r in rows if "inside_iqr" in r]
    if numeric:
        inside = sum(r["inside_iqr"] for r in numeric)
        print(f"## Numeric/date: outcome inside our middle-50% range on {inside} of "
              f"{len(numeric)} (well calibrated is about half; far fewer = too narrow, "
              f"far more = too wide)\n")
    print("## Each question (worst first)")
    def badness(r):
        if "log_score" in r:
            return r["log_score"]
        if "inside_iqr" in r:
            return 0 if r["inside_iqr"] else -1
        return math.log2(r["p"]) if r.get("p") else 0
    for r in sorted(rows, key=badness):
        if "p" in r and r["type"] == "binary":
            ours = f"we said {r['p']:.0%} Yes"
        elif "median" in r:
            ours = f"our median {r['median']} (0-1 scale)"
        elif "p" in r:
            ours = f"we gave the winner {r['p']:.0%}"
        else:
            ours = "forecast format not read"
        print(f"- [{r['title']}](https://www.metaculus.com/questions/{r['id']}/): "
              f"resolved **{r['resolution']}**, {ours}")


if __name__ == "__main__":
    main()
