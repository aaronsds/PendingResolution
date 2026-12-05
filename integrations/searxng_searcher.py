"""Free, local web + news search through a SearXNG instance (Ember runs one on 127.0.0.1:31337).

Returns the top results (title, date, URL, snippet) as plain text for the forecaster.
Standard library only.
"""

import asyncio
import json
import os
import urllib.parse
import urllib.request


class SearxngSearcher:
    def __init__(self, base_url: str | None = None, max_results: int = 12) -> None:
        self.base_url = (
            base_url or os.getenv("SEARXNG_URL") or "http://127.0.0.1:31337"
        ).rstrip("/")
        self.max_results = max_results

    async def invoke(self, query: str) -> str:
        return await asyncio.to_thread(self.get_formatted_results, query)

    def _search(self, query: str, categories: str) -> list[dict]:
        params = urllib.parse.urlencode(
            {"q": query[:200], "format": "json", "categories": categories}
        )
        with urllib.request.urlopen(f"{self.base_url}/search?{params}", timeout=30) as r:
            return json.load(r).get("results", [])

    def get_formatted_results(self, query: str) -> str:
        seen: set[str] = set()
        merged: list[dict] = []
        # News first (freshest signal), then general web for background.
        for categories in ("news", "general"):
            try:
                results = self._search(query, categories)
            except Exception as error:
                results = []
                merged.append({"title": f"(search {categories} failed: {error})"})
            for item in results:
                url = item.get("url")
                if url and url not in seen:
                    seen.add(url)
                    merged.append(item)
        lines = []
        for rank, item in enumerate(merged[: self.max_results], start=1):
            date = (item.get("publishedDate") or "")[:10]
            head = f"{rank}. {item.get('title', '')}" + (f" ({date})" if date else "")
            lines.append(
                f"{head}\n   {item.get('url', '')}\n   {item.get('content', '')}".rstrip()
            )
        return "\n\n".join(lines) or "No search results found."
