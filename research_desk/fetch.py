"""Careful page fetching for the research desk (standard library only).

Read-only GETs with a size cap and timeout, and a guard so a link in a
question or a search result can never make the bot open anything on the Mac
itself or the home network (the Mac runs Ember's own services on 127.0.0.1).
"""

import html
import ipaddress
import re
import socket
import ssl
import urllib.parse
import urllib.request
from html.parser import HTMLParser

MAX_BYTES = 2_000_000
TIMEOUT = 20
USER_AGENT = "Mozilla/5.0 (Macintosh; forecasting research bot) AppleWebKit/537.36"


class BlockedUrl(Exception):
    pass


def check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedUrl(f"not a web address: {url}")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443)
    except socket.gaierror as error:
        raise BlockedUrl(f"can't resolve {parts.hostname}: {error}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise BlockedUrl(f"{parts.hostname} points inside the home network ({ip})")


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)  # every hop is checked, not just the first
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _ssl_context() -> ssl.SSLContext:
    # uv's standalone Python doesn't read the macOS keychain, so some sites
    # (e.g. the ECB) failed certificate checks. Use certifi's CA bundle.
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


_opener = urllib.request.build_opener(
    _SafeRedirects, urllib.request.HTTPSHandler(context=_ssl_context())
)


def get(url: str, accept: str = "text/html,*/*") -> tuple[str, str, str]:
    """Returns (final_url, content_type, body_text)."""
    check_url(url)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": accept}
    )
    with _opener.open(request, timeout=TIMEOUT) as response:
        content_type = response.headers.get("Content-Type", "")
        body = response.read(MAX_BYTES)
        charset = response.headers.get_content_charset() or "utf-8"
        return response.geturl(), content_type, body.decode(charset, errors="replace")


ROW_MARK = "\u2063"  # invisible marker: this line is a table row


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._pre = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "pre":
            self._pre += 1
            self.parts.append("\n")
        elif tag == "tr":
            self.parts.append("\n" + ROW_MARK)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "pre" and self._pre:
            self._pre -= 1
        elif tag in ("td", "th") and not self._skip:
            self.parts.append(" | ")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            # Line breaks in the HTML source are just spacing (they split table rows
            # apart on GOV.UK); real breaks come from block tags. <pre> keeps its own.
            self.parts.append(data if self._pre else re.sub(r"\s+", " ", data))


def html_to_text(page: str, limit: int = 12_000) -> tuple[str, str]:
    """Returns (title, readable text) with boilerplate tags dropped."""
    parser = _TextExtractor()
    try:
        parser.feed(page)
    except Exception:
        pass
    text = "".join(parser.parts)
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    # Keep prose, table rows (cells joined with " | ") and short lines with numbers;
    # drop short menu and button labels. Until 2026-12-28 every line of 25 characters
    # or less was dropped, which deleted table cells: the GOV.UK small-boats table
    # (405 arrived, 463 prevented) reached Ember as nothing.
    kept = []
    for line in lines:
        if line.startswith(ROW_MARK):
            row = " | ".join(c.strip() for c in line[1:].split("|") if c.strip())
            if row:
                kept.append(row)
        elif len(line) > 25 or (re.search(r"\d", line) and len(line) > 2):
            kept.append(line)
    return parser.title.strip(), "\n".join(kept)[:limit]


def strip_tags(fragment: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", fragment)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()
