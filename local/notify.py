"""Send one line to the phone through Ember's ntfy (same channel as Ember's reminders).

Reads the topic and token from Ember's own secrets file; prints a note and
exits quietly if phone alerts aren't set up.
"""

import json
import sys
import urllib.request
from pathlib import Path

SECRETS = Path.home() / "Library/Application Support/ember/ntfy/alerts.json"
NTFY = "http://127.0.0.1:31345"


def main() -> None:
    text = " ".join(sys.argv[1:]).strip()[:1500]  # ntfy refuses very long messages
    if not text:
        return
    try:
        secrets = json.loads(SECRETS.read_text())
        request = urllib.request.Request(
            f"{NTFY}/{secrets['topic']}",
            data=text.encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {secrets['token']}",
                "Title": "Forecasting bot",
                "Tags": "crystal_ball",
            },
        )
        urllib.request.urlopen(request, timeout=10).read()
    except Exception as error:
        print(f"phone alert not sent: {error}")


if __name__ == "__main__":
    main()
