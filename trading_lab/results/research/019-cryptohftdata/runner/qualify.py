"""One-off, documentation-only integration test. No market data endpoints."""
import datetime
import hashlib
from html.parser import HTMLParser
import importlib.util
import json
import os
import platform
import re
import resource
import shutil
import sys
import urllib.error
import urllib.request

DOCS = {
    "provider_terms": "https://www.cryptohftdata.com/terms",
    "provider_pricing": "https://www.cryptohftdata.com/pricing",
    "provider_orderbook": "https://www.cryptohftdata.com/docs/rest-orderbook",
    "exchange_terms": "https://www.binance.com/en/terms",
}
DOC_BYTES = 2 * 1024**2
FILE_BYTES = 100_000_000


def size_ok(status, lengths, encoding):
    return (status == 200 and len(lengths) == 1 and
            re.fullmatch(r"[1-9][0-9]{0,8}", lengths[0]) is not None
            and int(lengths[0]) <= FILE_BYTES
            and encoding.lower() == "identity")


class Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag in ("p", "li", "h1", "h2", "h3", "div", "br", "section"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if tag in ("p", "li", "div", "section"):
            self.parts.append("\n")

    def handle_data(self, text):
        if not self.skip:
            self.parts.append(text.replace("\n", " "))


class FixedOrigin(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def inspect(key):
    url = DOCS[key]
    rec = dict(key=key, url=url, utc=datetime.datetime.now(datetime.UTC).isoformat())
    request = urllib.request.Request(url, headers={"User-Agent": "AI-Trading-Lab/019 documentation qualification",
                                                   "Accept-Encoding": "identity"})
    try:
        with urllib.request.build_opener(FixedOrigin()).open(request, timeout=9) as r:
            rec.update(http=r.status, type=r.headers.get_content_type())
            if r.status != 200 or rec["type"] != "text/html":
                return rec
            raw = r.read(DOC_BYTES + 1)
            if len(raw) > DOC_BYTES:
                return dict(rec, reason="documentation_size_limit")
            rec.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            parser = Visible()
            parser.feed(raw.decode("utf-8"))
            parser.close()
            lines = [" ".join(s.split()) for s in "".join(parser.parts).splitlines()]
            # Read only legal / pricing clauses, never emit data or document examples.
            if key != "provider_orderbook":
                pattern = {"provider_terms": r"internal|redistribut|processor|exchange.{0,30}(terms|rights)|ownership|train|public.{0,12}source|jurisdiction|restrict|warrant",
                           "exchange_terms": r"market data|non.display|data licen[cs]|market information",
                           "provider_pricing": r"free|no.*key|without.*key"}[key]
                clauses = [s for s in lines if re.search(pattern, s, re.I) and not re.search(r"@|https?://\S+\?", s)]
                rec["clause_count"] = len(clauses)
                rec["clauses"] = list(dict.fromkeys(clauses))[:24]
                rec["clauses"] = [s[:900] for s in rec["clauses"]]
            else:
                rec["known_fields_mentioned"] = [k for k in ("event_type", "first_update_id",
                    "final_update_id", "prev_final_update_id", "last_update_id", "received_time")
                    if any(k in s for s in lines)]
    except urllib.error.HTTPError as e:
        rec["http"] = e.code
    except Exception as e:
        rec.update(error=type(e).__name__, cause=type(getattr(e, "reason", None)).__name__)
    return rec


def main():
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        sys.exit("hosted qualification only")
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    metrics = dict(machine=platform.machine(), python=platform.python_version(), vcpu=os.cpu_count(),
                   available_tmp_bytes=shutil.disk_usage(os.environ["RUNNER_TEMP"]).free,
                   address_space_limit=resource.getrlimit(resource.RLIMIT_AS)[0],
                   installed={k: importlib.util.find_spec(k) is not None for k in
                              ("pyarrow", "duckdb", "zstandard")}, image=os.getenv("ImageVersion"),
                   file_requests=0, file_bytes=0)
    print("Q019 " + json.dumps(metrics), flush=True)
    for k in DOCS:
        print("Q019 " + json.dumps(inspect(k)), flush=True)


if __name__ == "__main__":
    main()
