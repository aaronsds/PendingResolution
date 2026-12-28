"""Cheap pre-check so scheduled runs skip the slow install when there's nothing to do.

Asks Metaculus (standard library only, no install needed) whether any open
question in the target tournaments still lacks a forecast from this bot
account. Writes run=true/false to $GITHUB_OUTPUT. On any error it says
run=true, so a Metaculus hiccup never makes the bot miss a question.
"""

import json
import os
import sys
import urllib.parse
import urllib.request

API = os.getenv("METACULUS_API_BASE_URL", "https://www.metaculus.com/api")
# Same IDs forecasting-tools uses: 33121 = Fall 2026 FutureEval, plus MiniBench.
TOURNAMENTS = sys.argv[1:] or ["33121", "minibench"]


def unforecasted_open_questions(tournament: str, token: str) -> list[str]:
    params = urllib.parse.urlencode(
        {"tournaments": tournament, "statuses": "open", "limit": 100, "with_cp": "true"}
    )
    request = urllib.request.Request(
        f"{API}/posts/?{params}", headers={"Authorization": f"Token {token}"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        posts = json.load(response)["results"]
    missing = []
    for post in posts:
        if "group_of_questions" in post:
            questions = post["group_of_questions"]["questions"]
        elif post.get("question"):
            questions = [post["question"]]
        else:
            continue  # notebooks and conditionals: the bot skips these anyway
        for q in questions:
            if q.get("status", "open") != "open":
                continue
            mine = q.get("my_forecasts") or {}
            # "latest" can be empty right after posting; any history counts.
            if not mine.get("latest") and not mine.get("history"):
                missing.append(f"{tournament}: {post.get('title', post['id'])}")
    return missing


def main() -> None:
    token = os.getenv("METACULUS_TOKEN", "")
    try:
        missing = []
        for tournament in TOURNAMENTS:
            missing += unforecasted_open_questions(tournament, token)
        run = bool(missing)
        print(f"{len(missing)} open question(s) without a forecast yet")
        for line in missing:
            print(f"  - {line}")
    except Exception as error:  # fail open
        print(f"Pre-check failed ({error}); running the bot anyway")
        run = True
    if os.getenv("FORCE_RUN") == "true":
        run = True
    with open(os.getenv("GITHUB_OUTPUT", os.devnull), "a") as out:
        out.write(f"run={'true' if run else 'false'}\n")
    print(f"run={run}")


if __name__ == "__main__":
    main()
