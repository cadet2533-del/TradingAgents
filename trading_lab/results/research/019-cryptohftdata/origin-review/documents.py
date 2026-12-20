"""Single-use 019 documentation contract test. No files, feeds, SDK, API calls or credentials."""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
import re
import resource
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

BASE = "https://developers.binance.com/docs/derivatives/usds-margined-futures/"
PAGES = {
    "wire": "https://www.cryptohftdata.com/docs/wire-format-binance-futures",
    "formats": "https://www.cryptohftdata.com/docs/wire-formats",
    "dataset": "https://www.cryptohftdata.com/datasets/binance-orderbook-data",
    "terms": "https://www.cryptohftdata.com/terms",
    "api_terms": "https://www.binance.com/en/about-legal/terms-binance-api",
    "general": BASE + "general-info",
    "rest": BASE + "market-data/rest-api/Order-Book",
    "stream": BASE + "websocket-market-streams/Diff-Book-Depth-Streams",
    "sync": BASE + "websocket-market-streams/How-to-manage-a-local-order-book-correctly",
}
MAX = 3 * 1024**2
KEY = "binance_futures/2026-09-02/12/BTCUSDT_orderbook.parquet"
FIELDS = "event_type first_update_id final_update_id prev_final_update_id last_update_id event_time transaction_time received_time symbol side price quantity order_count".split()
MATCH = {
    "wire": r"@depth|/depth|order.?book|rest |snapshot|incremental|delta|sourced|collect|fapi|header|bookticker|sequence|record|reconstruct|version|updated|parquet|\.vision|endpoint|native|diff.depth|depthupdate|websocket",
    "formats": r"binance|collect|order.?book|source|raw |version|updated|disclaimer|provenance|archive|right|license|ownership|exchange feed",
    "dataset": r"futures|snapshot|source|@depth|api|websocket|incremental|license|commercial|right|BTCUSDT|depth|Sept|2026-09-02|2026/09/02|5,451,975|reconstruct|redistribut|version",
    "terms": r"internal|sell|third.part|licen[sc]|personal|own|rights|commercial|reconstruc|distribut|process|exchange|terms of use|warranty|law|region|training|jurisdiction|sources|2026",
    "api_terms": r"licen[sc]|market data|non.display|public|redistribut|third.part|api key|intellectual property|websocket|data rights|copyright|resell|internal use|restriction|territor|jurisdiction|updated|effective",
    "general": r"NONE|security type|API.key|public|market data|order book|wss:|term[s ]|license|base endpoint|IP limit",
    "rest": r"GET|depth|order book|weight|limit|RPI|public|API.key|lastUpdate",
    "stream": r"depth|update|price|RPI|symbol|book",
    "sync": r"depth|update|snapshot|event|stream|price|quantity|previous|remove",
}


class DenyRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.links = [], []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "svg", "noscript", "pre", "nav"):
            self.skip += 1
        if self.skip:
            return
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if re.search(r"licen[cs]|legal|terms|/polic|conditions|usage-policy|binance.*\.pdf", href, re.I):
                if not re.search(r"[@?#\s]", href) and len(href) < 220:
                    self.links.append(href)
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "br", "section", "title", "pre"):
            self.parts.append("\n")
        if tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "svg", "noscript", "pre", "nav"):
            self.skip = max(0, self.skip - 1)
        if not self.skip and tag in ("p", "li", "div", "tr", "h1", "h2", "h3", "h4", "pre", "title"):
            self.parts.append("\n")

    def handle_data(self, text):
        if not self.skip:
            self.parts.append(text.replace("\n", " "))


def extract(name, html):
    doc = Text()
    doc.feed(html)
    doc.close()
    prose = list(dict.fromkeys(" ".join(line.split()) for line in "".join(doc.parts).splitlines() if line.strip()))
    visible = "\n".join(prose)
    # No blocks of sample data or executable examples. Never follow links within HTML.
    lines = []
    limit = 4900 if name in ("wire", "terms", "api_terms", "dataset") else 2600
    for i, line in enumerate(prose, 1):
        if (len(line) < 5 or not re.search(MATCH[name], line, re.I)
                or re.search(r"[\{\}\[\]]|(?:[\w.-]+)@[\w.-]+\.[a-z]+|\b202[78]-|[?&]\w+=|(?:\d+\.\d+\s+){2}", line)
                or not re.search(r"[a-zA-Z]{3}", line)):
            continue
        if limit <= 0:
            break
        excerpt = line[:min(490, limit)]
        lines.append([i, excerpt])
        limit -= len(excerpt)
    return dict(unique_lines=len(prose), matches=lines, key_in_prose=KEY in visible,
                key_in_html=KEY in html, referenced_fields=[f for f in FIELDS if f in visible],
                legal_links=sorted(set(doc.links))[:8])


def now():
    return datetime.now(timezone.utc).isoformat()


def inspect(name):
    url = PAGES[name]
    seen = []
    result = dict(id=name, requests=seen)
    for _ in range(3):
        part = dict(url=url, start_utc=now())
        seen.append(part)
        try:
            request = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "AI-Trading-Lab/019 documentation contract"})
            with build_opener(DenyRedirect).open(request, timeout=4) as r:
                part.update(http=r.status, content_type=r.headers.get_content_type())
                if r.status != 200 or part["content_type"] != "text/html":
                    break
                data = r.read(MAX + 1)
                if len(data) > MAX:
                    part["error"] = "limit"
                    break
                part.update(sha256=sha256(data).hexdigest(), bytes=len(data))
                if r.headers.get("Last-Modified"):
                    part["last_modified"] = r.headers["Last-Modified"][:64]
                result.update(extract(name, data.decode("utf-8")))
        except HTTPError as error:
            part["http"] = error.code
            to = urljoin(url, error.headers.get("Location", ""))
            dest = urlsplit(to)
            if (error.code in (301, 302, 307, 308) and to not in [x["url"] for x in seen]
                    and dest.scheme == "https" and dest.netloc == urlsplit(url).netloc == "developers.binance.com"
                    and dest.path.startswith(("/docs/", "/en/docs/"))
                    and not dest.query and not dest.fragment and "/download" not in dest.path):
                url = to
                continue
        except Exception as error:
            part["error"] = type(error).__name__
        finally:
            part["end_utc"] = now()
        break
    return result


if __name__ == "__main__":
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("only the approved hosted documentation job")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    for label in PAGES:
        print("DOC019 " + json.dumps(inspect(label), ensure_ascii=False), flush=True)
