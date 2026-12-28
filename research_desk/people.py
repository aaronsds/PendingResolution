"""People map: for questions a few people decide, read what the deciders and the
people around them (advisers, spokespeople, deputies, allies, rivals) post publicly.

Rules (Shoshin, 2026-12-27):
- Only questions decided by a few identifiable people (deals, votes, appointments,
  ceasefires). Ember decides that first; everything else skips the map.
- Public, professional accounts only. No family members or private individuals.
- An account is used only if it is verified: a Bluesky account Bluesky marks as
  verified, or whose handle is an official domain (only the domain's owner can set
  that); a Telegram channel with Telegram's verified badge.
- Only posts dated on or before the cutoff (now when live; the original forecast
  time in replays). Posts without a date are dropped.
- Per-question maps are saved OUTSIDE the public repo
  (~/AI/pendingresolution-data/people/). X is not used (paid API).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone

from research_desk import fetch

DATA_DIR = os.path.expanduser(os.getenv("PEOPLE_DATA_DIR", "~/AI/pendingresolution-data/people"))
OFFICIAL_DOMAIN = re.compile(
    r"\.(gov|mil|int|europa\.eu|gouv\.fr|gob\.[a-z]{2}|gov\.[a-z]{2}|go\.[a-z]{2}|gc\.ca|govt\.nz|"
    r"bund\.de|admin\.ch|parliament\.uk|senate\.gov|house\.gov|un\.org|nato\.int)$|^[a-z0-9-]+\.(gov|gouv\.fr)$"
)

MAP_PROMPT = """Question: {title}

{details}

Is the outcome of this question decided mainly by a FEW identifiable people (for example a deal, a vote, an appointment, a ceasefire, a court ruling, a corporate decision)? Questions about prices, yields, weather, statistics or counts are NOT.

If not, answer exactly: {{"few_deciders": false}}

If yes, answer with JSON only:
{{"few_deciders": true,
  "people": [
    {{"name": "...", "role": "decider" | "adviser" | "spokesperson" | "deputy" | "ally" | "rival" | "negotiator",
      "of": "name of the decider they are close to, or empty for a decider",
      "position": "their public job title",
      "language": "ISO code of the language they post in",
      "bluesky": "handle if you are confident it is theirs, else empty",
      "telegram": "public channel name if you are confident it is theirs, else empty"}}
  ]}}
Up to 4 deciders and up to 3 people around each. Public figures acting in a professional role only: never family members or private individuals."""


def _ts(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _first_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", (text or "").lower()) if len(w) >= 4}


def _bsky_json(method: str, **params) -> dict:
    url = f"https://public.api.bsky.app/xrpc/{method}?" + urllib.parse.urlencode(params)
    _, _, body = fetch.get(url, accept="application/json")
    return json.loads(body)


def _bsky_verified(profile: dict) -> bool:
    handle = (profile.get("handle") or "").lower()
    status = ((profile.get("verification") or {}).get("verifiedStatus") or "").lower()
    return status == "valid" or bool(OFFICIAL_DOMAIN.search(handle))


def _name_matches(name: str, display: str) -> bool:
    """Every part of the name (3+ letters) must appear: a shared surname is not enough."""
    parts = [p for p in re.findall(r"\w+", name.lower()) if len(p) >= 3]
    hay = (display or "").lower()
    return bool(parts) and all(p in hay for p in parts)


def find_bluesky(name: str, guess: str = "") -> str | None:
    """A verified Bluesky account for this person, or None."""
    candidates = []
    if guess:
        try:
            candidates.append(_bsky_json("app.bsky.actor.getProfile", actor=guess.lstrip("@")))
        except Exception:
            pass
    try:
        candidates += _bsky_json("app.bsky.actor.searchActors", q=name, limit=5).get("actors", [])
    except Exception:
        pass
    for p in candidates:
        if _bsky_verified(p) and _name_matches(name, p.get("displayName", "") + " " + p.get("handle", "")):
            return p["handle"]
    return None


def bluesky_posts(handle: str, cutoff: float) -> list[tuple[float, str, str]]:
    feed = _bsky_json("app.bsky.feed.getAuthorFeed", actor=handle, limit=100).get("feed", [])
    out = []
    for item in feed:
        post = item.get("post", {})
        rec = post.get("record", {})
        t = _ts(rec.get("createdAt"))
        if t is None or t > cutoff:
            continue
        rkey = post.get("uri", "").rsplit("/", 1)[-1]
        out.append((t, f"https://bsky.app/profile/{handle}/post/{rkey}", rec.get("text", "")[:600]))
    return out


def telegram_posts(channel: str, name: str, cutoff: float) -> list[tuple[float, str, str]]:
    """Posts from a channel with Telegram's verified badge whose title matches the name."""
    url = f"https://t.me/s/{channel.lstrip('@')}"
    _, _, page = fetch.get(url)
    header = page.split("tgme_widget_message_wrap")[0]
    title = re.search(r'tgme_channel_info_header_title[^>]*>(.*?)</div>', header, re.S)
    if "verified-icon" not in header or not title or not _name_matches(name, fetch.strip_tags(title.group(1))):
        return []
    out = []
    for block in page.split("tgme_widget_message_wrap")[1:]:
        body = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', block, re.S)
        when = re.search(r'<time[^>]*datetime="([^"]+)"', block)
        link = re.search(r'href="(https://t\.me/[^"/]+/\d+)"', block)
        t = _ts(when.group(1)) if when else None
        if body and t is not None and t <= cutoff:
            out.append((t, link.group(1) if link else url, fetch.strip_tags(body.group(1))[:600]))
    return out


def gather(people: list[dict], topic: str, cutoff: float, per_person: int = 3, total: int = 16):
    """Verified accounts and their most relevant posts before the cutoff."""
    topic_words = _words(topic)
    accounts, posts = [], []
    for person in people[:16]:
        name = person.get("name", "")
        found = []
        handle = find_bluesky(name, person.get("bluesky", ""))
        if handle:
            try:
                found += bluesky_posts(handle, cutoff)
                accounts.append(f"Bluesky @{handle}")
            except Exception:
                pass
        if person.get("telegram"):
            try:
                tg = telegram_posts(person["telegram"], name, cutoff)
                if tg:
                    accounts.append(f"Telegram @{person['telegram']}")
                found += tg
            except Exception:
                pass
        scored = sorted(found, key=lambda x: (len(_words(x[2]) & topic_words), x[0]), reverse=True)
        for t, url, text in scored[:per_person]:
            if _words(text) & topic_words:
                posts.append((person, t, url, text))
        time.sleep(0.3)
    posts.sort(key=lambda x: -x[1])
    return accounts, posts[:total]


def format_brief(people: list[dict], accounts: list[str], posts) -> str:
    lines = ["People close to the decision (a public, verified account's own words; who said it matters, "
             "a spokesperson's line is the official position, a rival's is not):"]
    for p in people:
        rel = p.get("role", "")
        rel += f" of {p['of']}" if p.get("of") else ""
        lines.append(f"- {p.get('name')} ({p.get('position', '')}; {rel})")
    if posts:
        lines.append("Their recent relevant posts, newest first:")
        for person, t, url, text in posts:
            day = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")
            lines.append(f"[{day}] {person.get('name')} ({person.get('role')}): {text.strip()} ({url})")
    else:
        lines.append(f"No relevant posts found on verified accounts ({len(accounts)} accounts checked).")
    return "\n".join(lines)


async def people_brief(ask, title: str, details: str, cutoff=None, key: str | None = None) -> tuple[str, dict]:
    """ask: async callable prompt -> text (Ember, thinking off).
    Returns (brief or "", record saved outside the repo)."""
    cutoff = _ts(cutoff) or time.time()
    raw = await ask(MAP_PROMPT.format(title=title, details=(details or "")[:4000]))
    plan = _first_json(raw)
    record = {"title": title, "cutoff": cutoff, "few_deciders": bool(plan.get("few_deciders"))}
    if not plan.get("few_deciders"):
        return "", record
    people = [p for p in plan.get("people") or [] if p.get("name")]
    accounts, posts = await asyncio.to_thread(gather, people, f"{title}\n{details}", cutoff)
    record.update(people=people, accounts=accounts, posts=len(posts))
    if key:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(os.path.join(DATA_DIR, f"{key}.json"), "w", encoding="utf-8") as f:
                json.dump(record, f, ensure_ascii=False, indent=1)
        except OSError:
            pass
    if not posts:  # nothing dated and relevant from a verified account: add nothing to the prompt
        return "", record
    return format_brief(people, accounts, posts), record
