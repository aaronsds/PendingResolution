"""Fit the yes/no calibration shift (BOT_LOGIT_SHIFT) on our resolved questions.

Reads ~/AI/pendingresolution-data/resolved.jsonl (tools/export_resolved.py).
Fits one log-odds shift with a shrinkage prior toward 0 (small samples lie),
checks it leave-one-out, and prints the recommended value. No LLM.
Optional: --since 2026-12-27 to use only forecasts made after a prompt change.
"""

import json
import math
import os
import sys

PATH = os.path.expanduser(os.getenv("EXPORT_PATH", "~/AI/pendingresolution-data/resolved.jsonl"))
PRIOR = float(os.getenv("SHIFT_PRIOR_SD") or 0.5)  # prior sd of the shift in log-odds


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def sig(x):
    return 1 / (1 + math.exp(-x))


def logscore(p, y):
    return math.log2(p if y else 1 - p) + 1  # 0 = coin flip, 1 = perfect


def fit(rows):
    best, best_obj = 0.0, -1e9
    for i in range(-300, 301):
        d = i / 100
        obj = sum(math.log(sig(logit(p) + d) if y else 1 - sig(logit(p) + d)) for p, y in rows)
        obj -= d * d / (2 * PRIOR * PRIOR)
        if obj > best_obj:
            best, best_obj = d, obj
    return best


def load(since=None):
    rows = []
    for line in open(PATH, encoding="utf-8"):
        r = json.loads(line)
        if r["type"] != "binary":
            continue
        if since and (r.get("forecast_time") or "") < since:
            continue
        vals = (r.get("forecast") or {}).get("forecast_values") or []
        if len(vals) == 2:
            rows.append((vals[1], str(r["resolution"]).lower() == "yes"))
    return rows


def main():
    since = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else None
    rows = load(since)
    if len(rows) < 10:
        print(f"only {len(rows)} yes/no results; too few to fit")
        return
    d = fit(rows)
    base = sum(logscore(p, y) for p, y in rows) / len(rows)
    loo = []
    for i in range(len(rows)):
        di = fit(rows[:i] + rows[i + 1:])
        p, y = rows[i]
        loo.append(logscore(sig(logit(p) + di), y))
    loo_avg = sum(loo) / len(loo)
    yes = [p for p, y in rows if y]
    no = [p for p, y in rows if not y]
    print(f"{len(rows)} yes/no questions ({len(yes)} Yes, {len(no)} No)")
    print(f"average forecast on Yes outcomes {sum(yes)/max(1,len(yes)):.0%}, on No outcomes {sum(no)/max(1,len(no)):.0%}")
    print(f"fitted shift {d:+.2f} log-odds (prior sd {PRIOR})")
    print(f"log score as posted {base:+.3f}; with shift, leave-one-out {loo_avg:+.3f}")
    verdict = "helps" if loo_avg > base + 0.01 else "does not clearly help"
    print(f"verdict: shift {verdict}. Recommended BOT_LOGIT_SHIFT={d/2 if loo_avg > base + 0.01 else 0:+.2f} "
          "(half the fit, because lessons.md already pushes the same way)")


if __name__ == "__main__":
    main()
