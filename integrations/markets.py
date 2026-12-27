"""Public betting-market prices for a question (no account or key needed).

Polymarket (gamma + clob public APIs) and Manifold (public API). Matching is a
cheap keyword overlap, so results are labelled "possible match": the forecaster
must check that the market asks the same thing before leaning on it.

at=<unix seconds> returns the price as it was then (for leak-free replays) and
drops markets created after that time.
"""

import json
import re
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "forecast-bot/1.0"}
STOP = {"the", "and", "for", "are", "any", "its", "will", "what", "which", "when", "before", "after", "than", "more", "less", "with", "from",
        "that", "this", "have", "been", "being", "there", "their", "into", "over", "under", "least",
        "most", "between", "2025", "2026", "2027", "january", "february", "march", "april", "june",
        "july", "august", "september", "october", "november", "december"}


def _get(url: str, timeout: int = 20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3 and w not in STOP}


def _overlap(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / max(1, len(wa | wb))


def _query(title: str) -> str:
    """The first six content words, in title order (stable between runs)."""
    seen, out = set(), []
    for w in re.findall(r"[a-z0-9]+", title.lower()):
        if len(w) >= 3 and w not in STOP and w not in seen:
            seen.add(w)
            out.append(w)
    return " ".join(out[:6])


def polymarket(title: str, at: float | None = None) -> list[dict]:
    out = []
    data = _get("https://gamma-api.polymarket.com/public-search?" +
                urllib.parse.urlencode({"q": _query(title), "limit_per_type": 5}))
    for ev in data.get("events") or []:
        for m in ev.get("markets") or []:
            q = m.get("question") or ev.get("title") or ""
            created = m.get("createdAt") or ev.get("createdAt") or ""
            if at and created and _iso(created) > at:
                continue
            try:
                prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
                tokens = json.loads(m.get("clobTokenIds") or "[]")
            except (ValueError, TypeError):
                continue
            if not prices:
                continue
            p = prices[0]
            if at and tokens:
                p = _poly_price_at(tokens[0], at)
                if p is None:
                    continue
            elif m.get("closed"):
                continue  # a closed market's current price is its outcome
            out.append({"source": "Polymarket", "question": q, "p_yes": p,
                        "volume": float(m.get("volume") or 0), "match": _overlap(title, q),
                        "url": f"https://polymarket.com/event/{ev.get('slug', '')}"})
    return out


def _poly_price_at(token: str, at: float) -> float | None:
    h = _get("https://clob.polymarket.com/prices-history?" + urllib.parse.urlencode(
        {"market": token, "startTs": int(at - 3 * 86400), "endTs": int(at), "fidelity": 60}))
    hist = [x for x in h.get("history") or [] if x.get("t", 0) <= at]
    return float(hist[-1]["p"]) if hist else None


def manifold(title: str, at: float | None = None) -> list[dict]:
    out = []
    data = _get("https://api.manifold.markets/v0/search-markets?" +
                urllib.parse.urlencode({"term": _query(title), "limit": 8}))
    for m in data or []:
        if m.get("outcomeType") != "BINARY":
            continue
        if at and m.get("createdTime", 0) / 1000 > at:
            continue
        p = m.get("probability")
        if at:
            p = _manifold_prob_at(m["id"], at)
        elif m.get("isResolved"):
            continue
        if p is None:
            continue
        out.append({"source": "Manifold (play money)", "question": m.get("question", ""), "p_yes": p,
                    "volume": float(m.get("volume") or 0), "match": _overlap(title, m.get("question", "")),
                    "url": m.get("url", "")})
    return out


def _manifold_prob_at(contract_id: str, at: float) -> float | None:
    bets = _get("https://api.manifold.markets/v0/bets?" + urllib.parse.urlencode(
        {"contractId": contract_id, "limit": 1000}))
    before = [b for b in bets if b.get("createdTime", 0) / 1000 <= at and "probAfter" in b]
    return float(max(before, key=lambda b: b["createdTime"])["probAfter"]) if before else None


def _iso(s: str) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def market_brief(title: str, at: float | None = None, min_match: float = 0.25) -> str:
    found = []
    for fn in (polymarket, manifold):
        try:
            found += fn(title, at)
            time.sleep(0.5)
        except Exception:
            continue  # a market site being down must never cost the forecast
    found = sorted((m for m in found if m["match"] >= min_match), key=lambda m: -m["match"])[:4]
    if not found:
        return ""
    lines = ["Betting markets (possible matches; check each asks the SAME thing, same deadline and "
             "threshold, before using it. If one matches and you disagree by more than 15 points, "
             "say why. Manifold is play money and thin; weight it less):"]
    for m in found:
        lines.append(f"- {m['source']}: \"{m['question']}\" -> {m['p_yes']:.0%} Yes "
                     f"(volume {m['volume']:,.0f})")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    print(market_brief(" ".join(sys.argv[1:]) or "Will the US and China extend their trade truce before 2027?"))
