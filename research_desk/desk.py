"""Primary-sources-first research for one forecasting question.

Order of work (each step only if time is left; see ResearchDesk.minutes):
 0. Outside view: Ember estimates a base rate BEFORE seeing any research, so
    the day's headlines don't swamp it.
 1. Plan: Ember tags the question with regions/topics from sources.yaml, names
    the key players, and writes search queries (also translated into the
    region's languages).
 2. Resolution source: links named in the question itself are read first.
 3. Key players' own channels listed in sources.yaml (Telegram, Bluesky).
 4. Official sites (governments, ministries, courts, data agencies), searched
    with site: filters, in English and the local languages.
 5. State media (labelled as that side's claims), then independent news only
    to fill gaps.
Every page that is opened gets read by Ember, translated if needed, and boiled
down to dated facts with the link. The brief keeps primary and secondary
material apart so the forecaster can weigh them differently.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from research_desk import fetch

logger = logging.getLogger(__name__)

SOURCES_FILE = Path(__file__).with_name("sources.yaml")
TIER_LABELS = {
    "resolution": "Resolution source named in the question",
    "own_words": "Key players' own channels",
    "official": "Official / first-hand sources",
    "official_guess": "Official sites Ember picked for a country not in sources.yaml (check the domain)",
    "state_media": "State media (what that government is saying, not verified fact)",
    "news": "Independent news (secondary)",
}


@dataclass
class Lead:
    tier: str
    url: str
    hint: str = ""  # search snippet or why it was picked


@dataclass
class Note:
    tier: str
    url: str
    title: str
    facts: str


@dataclass
class Plan:
    regions: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    key_players: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    native_queries: dict[str, list[str]] = field(default_factory=dict)
    extra_countries: list[dict] = field(default_factory=list)  # not in sources.yaml
    data_sources: list[str] = field(default_factory=list)  # Ember's guesses at the resolution data page


_STOPWORDS = {"will", "what", "which", "when", "before", "after", "than", "more", "less", "with", "from",
              "that", "this", "have", "been", "there", "their", "into", "over", "under", "least", "most",
              "between", "about", "official", "statement", "news", "latest", "report", "data", "release",
              "2025", "2026", "2027", "january", "february", "march", "april", "june", "july", "august",
              "september", "october", "november", "december"}


def _no_site(query) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\bsite:\S+", " ", str(query))).strip()[:200]


_CJK = r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
_CJK_COMMON = set("的一是在了不和有大这中人上为们地个用工时要动国以我到他会作来分生对于学下级就年月日")


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _terms(text: str, query: bool = False) -> set[str]:
    """Meaningful words: 4+ letter words (stemmed), acronyms (ECB, CPI, US), single
    CJK characters (so Simplified and Traditional still share most of them), and
    letter triples for other scripts (Arabic, Hebrew, Cyrillic...)."""
    text = re.sub(r"site:\S+", " ", text)
    lower = text.lower()
    words = {_stem(w) for w in re.findall(r"[a-z]{4,}", lower) if w not in _STOPWORDS}
    if query:
        words |= {w.lower() for w in re.findall(r"\b[A-Z]{2,5}\b", text)}
    else:
        words |= set(re.findall(r"\b[a-z]{2,5}\b", lower))
    words |= {c for c in re.findall(f"[{_CJK}]", text) if c not in _CJK_COMMON}
    for w in re.findall(r"[^\W\d_]{3,}", lower):
        if not w.isascii() and not re.match(f"[{_CJK}]", w):
            words |= {w[i:i + 3] for i in range(len(w) - 2)}
    return words


def _score(query: str, result_text: str) -> int:
    q = _terms(query, query=True)
    if not q:
        return 1  # nothing to compare on: keep
    return len(q & _terms(result_text))


def _relevant(query: str, result_text: str) -> bool:
    return _score(query, result_text) > 0


def _log_extra(question, kind: str, used: bool) -> None:
    """Record which live questions got a market or people block, outside the repo,
    so tools can later score those questions against the rest."""
    path = os.path.expanduser("~/AI/pendingresolution-data/live_extras.jsonl")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"post_id": getattr(question, "id_of_post", None), "kind": kind, "used": used,
                                "time": datetime.datetime.now(datetime.timezone.utc).isoformat()}) + "\n")
    except OSError:
        pass
    logger.info(f"desk: {kind} {'added' if used else 'nothing found'} for {getattr(question, 'page_url', '')}")


def _load_sources() -> dict:
    with open(SOURCES_FILE) as handle:
        return yaml.safe_load(handle) or {}


def _first_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}


class ResearchDesk:
    def __init__(
        self,
        llm,  # anything with `await llm.invoke(prompt) -> str` (Ember, thinking off)
        searxng_url: str | None = None,
        minutes: float | None = None,
        max_pages: int | None = None,
    ) -> None:
        self.llm = llm
        self.searxng_url = (
            searxng_url or os.getenv("SEARXNG_URL") or "http://127.0.0.1:31337"
        ).rstrip("/")
        self.minutes = float(minutes or os.getenv("BOT_RESEARCH_MINUTES") or 12)
        self.max_pages = int(max_pages or os.getenv("BOT_RESEARCH_PAGES") or 16)
        self.sources = _load_sources()

    # ------------------------------------------------------------------ main
    async def research(self, question) -> str:
        started = time.monotonic()
        deadline = started + self.minutes * 60
        text = question.question_text
        rules = f"{question.resolution_criteria or ''}\n{question.fine_print or ''}"

        outside_view = await self._outside_view(question)
        plan = await self._plan(question)
        entries = self._entries_for(plan)
        log = [f"regions/topics: {', '.join(plan.regions + plan.topics) or 'none matched'}"]
        if plan.extra_countries:
            log.append("Ember-picked sites for: " + ", ".join(c["name"] for c in plan.extra_countries))

        notes: list[Note] = []
        posts = await self._own_words(entries, plan, text, rules)

        leads: list[Lead] = []
        leads += self._resolution_leads(question)
        leads += [Lead("resolution", u, "Ember's pick for the data source") for u in plan.data_sources]
        leads += await self._broad_leads(entries, plan)
        leads += await self._site_leads(entries, plan, "primary", "official", per_domain=2)
        if plan.extra_countries:
            guessed = [{"primary": c["domains"]} for c in plan.extra_countries]
            leads += await self._site_leads(guessed, plan, "primary", "official_guess", per_domain=2)
        leads += await self._site_leads(entries, plan, "state_media", "state_media", per_domain=1)
        leads += await self._news_leads(entries, plan)

        seen: set[str] = set()
        opened = 0
        for lead in self._prioritize(leads):
            if opened >= self.max_pages or time.monotonic() > deadline:
                log.append(f"stopped at {opened} pages (time or page budget)")
                break
            if lead.url in seen:
                continue
            seen.add(lead.url)
            note = await self._read(lead, text, rules)
            opened += 1
            if note:
                notes.append(note)

        minutes_used = (time.monotonic() - started) / 60
        log.append(f"opened {opened} pages, kept {len(notes)}, {minutes_used:.1f} min")
        logger.info(f"Research desk for {question.page_url}: {'; '.join(log)}")
        brief = self._brief(outside_view, plan, posts, notes, log)
        if (os.getenv("BOT_PEOPLE") or "off") == "on":
            try:
                from research_desk.people import people_brief
                people, _ = await people_brief(
                    self.llm.invoke, text, f"{question.background_info or ''}\n{rules}",
                    key=str(getattr(question, "id_of_post", "") or ""),
                )
                if people:
                    brief += "\n\n" + people
                _log_extra(question, "people", bool(people))
            except Exception as error:
                logger.info(f"desk: people map failed ({str(error)[:120]})")
        if (os.getenv("BOT_SOCIAL") or "off") == "on":
            try:
                from research_desk.social import social_brief
                social = await asyncio.to_thread(social_brief, text)
                if social:
                    brief += "\n\n" + social
                _log_extra(question, "social", bool(social))
            except Exception as error:
                logger.info(f"desk: social posts failed ({str(error)[:120]})")
        if (os.getenv("BOT_MARKETS") or "off") == "on":
            try:
                from integrations.markets import market_brief
                markets = await asyncio.to_thread(market_brief, question.question_text)
                if markets:
                    brief += "\n\n" + markets
                _log_extra(question, "markets", bool(markets))
            except Exception as error:
                logger.info(f"desk: market check failed ({str(error)[:120]})")
        return brief

    # Share of the page budget each kind of source gets on the first pass, so
    # a long list of official sites can't crowd out state media and news
    # entirely. Leftover budget then goes down the list in priority order.
    QUOTAS = {"resolution": 4, "official": 6, "official_guess": 2, "state_media": 2, "news": 2}

    # People-search sites and personal profiles: never useful for a forecast, and
    # Shoshin's rule is no lookups of private individuals. They also burn the page budget.
    JUNK = re.compile(
        r"(^|\.)(whitepages|spokeo|beenverified|truepeoplesearch|fastpeoplesearch|peoplefinders|"
        r"radaris|mylife|intelius|instantcheckmate|zabasearch|411|pipl|clustrmaps|"
        r"pinterest|etsy|amazon|ebay|aliexpress|temu)\.[a-z.]+$"
    )

    def _is_junk(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        if self.JUNK.search(host):
            return True
        return host.endswith("linkedin.com") and parsed.path.startswith(("/in/", "/pub/"))

    def _prioritize(self, leads: list[Lead]) -> list[Lead]:
        first, rest, used = [], [], {}
        leads = [lead for lead in leads if not self._is_junk(lead.url)]
        for lead in leads:
            if used.get(lead.tier, 0) < self.QUOTAS.get(lead.tier, 2):
                used[lead.tier] = used.get(lead.tier, 0) + 1
                first.append(lead)
            else:
                rest.append(lead)
        return first + rest

    # --------------------------------------------------------- 0. outside view
    async def _outside_view(self, question) -> str:
        prompt = f"""Before any research, give the OUTSIDE VIEW for this forecasting question.
Name the best reference class (similar past situations), say roughly how often the
outcome happened in that class over a comparable time window, and give a base-rate
estimate. Use only general knowledge, no current news. Under 120 words.

Match the reference class to the time left. If the question resolves within weeks or
a few months on a market price, index, poll average or other running number, the
reference class is "where it is now plus typical moves over that many days", NOT its
long-run history; say so, and say that the current value must be looked up.

Today is {datetime.date.today().isoformat()}.

Question: {question.question_text}
Resolution: {question.resolution_criteria}"""
        try:
            return (await self.llm.invoke(prompt)).strip()
        except Exception as error:
            return f"(outside view failed: {error})"

    # ----------------------------------------------------------------- 1. plan
    async def _plan(self, question) -> Plan:
        regions = self.sources.get("regions", {})
        topics = self.sources.get("topics", {})
        menu = "\n".join(
            f"- {key}: {', '.join(map(str, entry.get('match', [])))}"
            for key, entry in {**regions, **topics}.items()
        )
        languages = sorted(
            {lang for entry in regions.values() for lang in entry.get("languages", [])}
        )
        prompt = f"""You plan research for a forecasting question. Reply with JSON only.

Question: {question.question_text}
Background: {(question.background_info or '')[:1500]}
Resolution: {question.resolution_criteria}

Pick the matching entries (zero or more) from this list:
{menu}

Return:
{{"entries": ["key", ...],
  "key_players": ["the people or institutions whose decisions or statements decide this", ...],
  "queries": ["2-3 short English search queries aimed at official statements, data or documents, not opinion"],
  "native_queries": {{"<ISO 639-1 language code>": ["the same queries translated, in that script"]}},
  "data_sources": ["full URLs of the pages that publish the exact data or decision this resolves on, and for running numbers a page showing today's value (e.g. a pollster's results table, a statistics office release page, a market quote page, a court docket)"],
  "other_countries": [{{"name": "...", "languages": ["ISO code"], "official_domains": ["government, ministry, central bank or statistics office domains, e.g. kantei.go.jp"]}}]}}
Give native_queries for every non-English language of the countries involved (listed entries use: {', '.join(languages)}).
Use other_countries only for countries central to the question that none of the listed entries cover; give only domains you are confident exist."""
        plan = Plan()
        try:
            data = _first_json(await self.llm.invoke(prompt))
        except Exception:
            data = {}
        for key in data.get("entries", []):
            if key in regions:
                plan.regions.append(key)
            elif key in topics:
                plan.topics.append(key)
        if not plan.regions and not plan.topics:  # fall back to keyword match
            haystack = f"{question.question_text} {question.background_info or ''}".lower()
            for key, entry in {**regions, **topics}.items():
                if any(str(word).lower() in haystack for word in entry.get("match", [])):
                    (plan.regions if key in regions else plan.topics).append(key)
        plan.key_players = [str(p) for p in data.get("key_players", [])][:6]
        # The desk adds site: filters itself; one inside Ember's query makes
        # "site:a site:b ..." that matches nothing (seen 2026-12-28).
        plan.queries = [_no_site(q) for q in data.get("queries", [])][:3] or [
            question.question_text[:200]
        ]
        for country in data.get("other_countries", []) or []:
            if isinstance(country, dict) and country.get("official_domains"):
                domains = [
                    str(d).strip().lower().removeprefix("https://").removeprefix("www.").split("/")[0]
                    for d in country["official_domains"]
                ]
                plan.extra_countries.append(
                    {"name": str(country.get("name", "")), "domains": [d for d in domains if "." in d][:5]}
                )
        plan.extra_countries = plan.extra_countries[:2]
        plan.data_sources = [
            str(u) for u in (data.get("data_sources") or []) if str(u).startswith("http")
        ][:3]
        native = data.get("native_queries") or {}
        if isinstance(native, dict):
            plan.native_queries = {
                str(lang)[:5]: [_no_site(q) for q in qs][:2]
                for lang, qs in list(native.items())[:4]
                if isinstance(qs, list) and str(lang).lower() != "en"
            }
        return plan

    def _entries_for(self, plan: Plan) -> list[dict]:
        regions = self.sources.get("regions", {})
        topics = self.sources.get("topics", {})
        picked = [regions[k] for k in plan.regions] + [topics[k] for k in plan.topics]
        return picked + [self.sources.get("global", {})]

    # ------------------------------------------------------ search helpers
    async def _search(self, query: str, categories: str = "general", language: str = "") -> list[dict]:
        params = {"q": query[:200], "format": "json", "categories": categories}
        if language:
            params["language"] = language
        url = f"{self.searxng_url}/search?{urllib.parse.urlencode(params)}"

        def call() -> list[dict]:
            import urllib.request

            with urllib.request.urlopen(url, timeout=30) as response:
                return json.load(response).get("results", [])

        try:
            results = await asyncio.to_thread(call)
        except Exception as error:
            logger.warning(f"search failed ({query!r}): {error}")
            return []
        # Yahoo (via SearXNG) began answering automated searches with results for
        # unrelated queries around 2026-12-26 (LinkedIn profiles, recipes, mittens).
        # Keep only results that share a meaningful word with the query.
        scored = [(_score(query, f"{r.get('title', '')} {r.get('content', '')} {r.get('url', '')}"), i, r)
                  for i, r in enumerate(results)]
        # most query words shared first; engine order breaks ties
        kept = [r for score, i, r in sorted(scored, key=lambda x: (-x[0], x[1])) if score > 0]
        logger.info(
            f"desk: search {query[:120]!r} -> kept {len(kept)}/{len(results)}; "
            + "; ".join(f"{','.join(r.get('engines') or [r.get('engine', '?')])}:{r.get('url', '')[:90]}" for r in kept[:8])
        )
        return kept

    # --------------------------------------------------- 2. resolution source
    def _resolution_leads(self, question) -> list[Lead]:
        blob = " ".join(
            str(x or "")
            for x in (question.resolution_criteria, question.fine_print, question.background_info)
        )
        urls = re.findall(r"https?://[^\s)\]>\"']+", blob)
        leads = []
        for url in dict.fromkeys(u.rstrip(".,;") for u in urls):
            if "metaculus.com" in url:
                continue
            leads.append(Lead("resolution", url, "named in the question"))
        return leads[:4]

    # ------------------------------------------------- 3. players' own words
    async def _own_words(self, entries: list[dict], plan: Plan, text: str, rules: str) -> list[Note]:
        notes: list[Note] = []
        for entry in entries:
            feeds = [(c, self._telegram) for c in entry.get("telegram", []) or []]
            feeds += [(h, self._bluesky) for h in entry.get("bluesky", []) or []]
            for name, reader in feeds:
                found = await asyncio.to_thread(reader, name)
                if not found:
                    continue
                url, title, posts = found
                note = await self._extract("own_words", url, title, posts, text, rules)
                if note:
                    notes.append(note)
        return notes

    @staticmethod
    def _telegram(channel: str) -> tuple[str, str, str] | None:
        """Latest public posts of a channel, from its t.me/s/ web preview."""
        url = f"https://t.me/s/{channel.lstrip('@')}"
        try:
            _, _, page = fetch.get(url)
        except Exception as error:
            logger.warning(f"telegram {channel}: {error}")
            return None
        posts = []
        for block in page.split("tgme_widget_message_wrap")[1:]:
            body = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', block, re.S)
            when = re.search(r'<time[^>]*datetime="([^"]+)"', block)
            link = re.search(r'href="(https://t\.me/[^"/]+/\d+)"', block)
            if body:
                posts.append(
                    f"[{(when.group(1) if when else '')[:10]}] {link.group(1) if link else ''}\n"
                    f"{fetch.strip_tags(body.group(1))[:800]}"
                )
        return (url, f"Telegram @{channel}", "\n\n".join(posts[-20:])) if posts else None

    @staticmethod
    def _bluesky(handle: str) -> tuple[str, str, str] | None:
        api = (
            "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?"
            + urllib.parse.urlencode({"actor": handle, "limit": 40})
        )
        try:
            _, _, body = fetch.get(api, accept="application/json")
            feed = json.loads(body).get("feed", [])
        except Exception as error:
            logger.warning(f"bluesky {handle}: {error}")
            return None
        posts = []
        for item in feed:
            post = item.get("post", {})
            record = post.get("record", {})
            rkey = post.get("uri", "").rsplit("/", 1)[-1]
            posts.append(
                f"[{record.get('createdAt', '')[:10]}] https://bsky.app/profile/{handle}/post/{rkey}\n"
                f"{record.get('text', '')[:800]}"
            )
        url = f"https://bsky.app/profile/{handle}"
        return (url, f"Bluesky @{handle}", "\n\n".join(posts)) if posts else None

    # ----------------------------------------------- 4/5. site-filtered search
    async def _site_leads(self, entries, plan: Plan, key: str, tier: str, per_domain: int) -> list[Lead]:
        domains = list(dict.fromkeys(d for e in entries for d in (e.get(key) or [])))[:8]
        queries: list[tuple[str, str]] = [(q, "") for q in plan.queries[:2]]
        for lang, translated in plan.native_queries.items():
            queries += [(q, lang) for q in translated[:1]]
        leads: list[Lead] = []
        ignored = 0  # domains in a row whose site: search came back with only other sites
        for domain in domains:
            if ignored >= 2:
                logger.info("desk: the engines are ignoring site:, skipping the remaining site searches")
                break
            found = 0
            for query, lang in queries:
                if found >= per_domain:
                    break
                results = await self._search(f"site:{domain} {query}", language=lang)
                in_domain = [r for r in results
                             if urllib.parse.urlsplit(r.get("url", "")).netloc.endswith(domain.split("/")[0])]
                if results and not in_domain:
                    break  # this domain's site: search is ignored; don't spend more queries on it
                for result in in_domain:
                    leads.append(Lead(tier, result.get("url", ""), result.get("content", "")[:300]))
                    found += 1
                    if found >= per_domain:
                        break
            ignored = ignored + 1 if found == 0 else 0
        return leads

    async def _broad_leads(self, entries, plan: Plan) -> list[Lead]:
        """Plain searches (English and local languages), sorted by who published
        each result. Doesn't depend on the search engines honouring site:."""
        primary = {d for e in entries for d in (e.get("primary") or [])}
        primary |= {d for c in plan.extra_countries for d in c["domains"]}
        state = {d for e in entries for d in (e.get("state_media") or [])}
        searches = [(q, "", "general") for q in plan.queries[:2]] + [(plan.queries[0], "", "news")]
        searches += [(qs[0], lang, "general") for lang, qs in plan.native_queries.items() if qs]
        leads: list[Lead] = []
        for query, lang, category in searches:
            for result in (await self._search(query, categories=category, language=lang))[:8]:
                url = result.get("url", "")
                host = urllib.parse.urlsplit(url).netloc.lower()
                hint = f"{result.get('title', '')}: {result.get('content', '')}"[:400]
                if any(host == d or host.endswith("." + d) for d in primary) or re.search(
                    r"\.(gov|gob|gouv|go|govt|mil)(\.[a-z]{2})?$|\.gov\.[a-z]{2}$|(^|\.)(un|europa|who|imf|nato)\.(org|int|eu)$",
                    host,
                ):
                    leads.append(Lead("official", url, hint))
                elif any(host == d or host.endswith("." + d) for d in state):
                    leads.append(Lead("state_media", url, hint))
                else:
                    leads.append(Lead("news", url, hint))
        return leads

    async def _news_leads(self, entries, plan: Plan) -> list[Lead]:
        leads = await self._site_leads(entries, plan, "media", "news", per_domain=1)
        if len(leads) < 3:  # nothing from the listed outlets: plain news search
            for result in (await self._search(plan.queries[0], categories="news"))[:4]:
                leads.append(Lead("news", result.get("url", ""), result.get("content", "")[:300]))
        return leads[:6]

    # ------------------------------------------------------- reading a page
    async def _read(self, lead: Lead, question_text: str, rules: str) -> Note | None:
        try:
            final_url, content_type, body = await asyncio.to_thread(fetch.get, lead.url)
        except Exception as error:
            logger.info(f"desk: can't open {lead.url} ({error})")
            return self._snippet_note(lead)
        if "html" in content_type or body.lstrip().startswith("<"):
            title, text = fetch.html_to_text(body)
        elif "json" in content_type or "text" in content_type or "csv" in content_type:
            title, text = final_url, body[:12_000]
        else:
            logger.info(f"desk: skipped {final_url} ({content_type or 'unknown type'})")
            return self._snippet_note(lead)
        if len(text) < 200:
            logger.info(f"desk: {final_url} had only {len(text)} chars of text (likely built by JavaScript)")
            return self._snippet_note(lead)
        note = await self._extract(lead.tier, final_url, title, text, question_text, rules)
        logger.info(f"desk: read {final_url} ({len(text)} chars) -> {'kept' if note else 'nothing relevant'}")
        return note

    @staticmethod
    def _snippet_note(lead: Lead) -> Note | None:
        """Sites like Reuters and AP refuse bots; their search preview is still worth a line."""
        if len(lead.hint) < 80 or lead.tier == "resolution":
            return None
        return Note(lead.tier, lead.url, "(search preview only; page couldn't be opened)", lead.hint)

    async def _extract(self, tier, url, title, text, question_text, rules) -> Note | None:
        final_url = url
        prompt = f"""You are a research assistant for a forecaster. Read the page below
(it may be in any language) and extract ONLY facts relevant to the question, in English.

Question: {question_text}
Resolution rules: {rules[:1500]}

Rules:
- One bullet per fact, each starting with the date it refers to if the page gives one.
- Quote official statements briefly and say who said them.
- Keep the link of a post or document when the text gives one.
- Note numbers exactly as written, including table rows.
- Also keep the latest values, trends, typical ranges, schedules and release dates for whatever the question measures, even when they are for an earlier period than the one asked about: a forecaster needs the recent history.
- Do not add anything that is not on the page. If nothing on the page is relevant, reply exactly NONE.

Page title: {title}
Page URL: {final_url}
---
{text}
---"""
        try:
            facts = (await self.llm.invoke(prompt)).strip()
        except Exception as error:
            logger.info(f"reader failed on {final_url}: {error}")
            return None
        if not facts or facts.upper().startswith("NONE"):
            return None
        return Note(tier, final_url, title[:150], facts[:2500])

    # ------------------------------------------------------------- the brief
    @staticmethod
    def _brief(outside_view: str, plan: Plan, posts: list[Note], notes: list[Note], log: list[str]) -> str:
        parts = ["## Outside view (estimated before any research)", outside_view]
        if plan.key_players:
            parts += ["", "## Key players", ", ".join(plan.key_players)]
        by_tier: dict[str, list[Note]] = {}
        for note in posts + notes:
            by_tier.setdefault(note.tier, []).append(note)
        for tier in TIER_LABELS:
            items = by_tier.get(tier)
            if not items:
                continue
            parts += ["", f"## {TIER_LABELS[tier]}"]
            for note in items:
                parts += [f"### {note.title}", note.url, note.facts]
        if not notes and not posts:
            parts += ["", "## Findings", "No relevant primary or secondary material was found."]
        parts += ["", f"(research log: {'; '.join(log)})"]
        return "\n".join(parts)
