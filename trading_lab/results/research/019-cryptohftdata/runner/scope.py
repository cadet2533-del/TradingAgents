"""Clarify the scope of published origin terms; document reads only."""
import datetime
import hashlib
import json
import re
import resource
import ssl
import urllib.error
import urllib.request

from qualify import DOC_BYTES, FixedOrigin, Visible

SOURCES = {
    "upstream_terms_canonical": "https://www.binance.com/en/about-legal/terms",
    "provider_binance_origin": "https://www.cryptohftdata.com/exchanges/binance",
    "provider_archive_scope": "https://www.cryptohftdata.com/docs/data-gaps-and-corrections",
    "provider_rest_transport": "https://www.cryptohftdata.com/docs/rest-introduction",
}
MATCH = re.compile(r"websocket|rest snapshot|collected|sourced|collects|archives? from|binance vision|"
                   r"100 mb|compressed|download url|redirect|signed url|parquet\.zst|"
                   r"market data|non-display|market information|license to use", re.I)


def inspect(label, url):
    record = dict(label=label, url=url, utc=datetime.datetime.now(datetime.UTC).isoformat())
    request = urllib.request.Request(url, headers={"User-Agent": "AI-Trading-Lab/019 documentation qualification",
                                                   "Accept-Encoding": "identity"})
    try:
        client = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()), FixedOrigin())
        with client.open(request, timeout=7) as r:
            record.update(http=r.status, type=r.headers.get_content_type())
            if r.status != 200 or record["type"] != "text/html":
                return record
            data = r.read(DOC_BYTES + 1)
            if len(data) > DOC_BYTES:
                return dict(record, reason="size")
            record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            p = Visible()
            p.feed(data.decode("utf-8"))
            p.close()
            lines = [" ".join(s.split()) for s in "".join(p.parts).splitlines()]
            # Documentation prose only; skip examples, external URLs and contact details.
            excerpts = [s for s in lines if 20 < len(s) < 1200 and MATCH.search(s)
                        and not re.search(r'[@{}<>\[\]=]|https?://|\b(?:2027|2028)-', s)]
            record["excerpt_count"] = len(excerpts)
            record["excerpts"] = list(dict.fromkeys(excerpts))[:15]
    except urllib.error.HTTPError as e:
        record["http"] = e.code
    except Exception as e:
        record["error"] = type(e).__name__
    return record


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for label, url in SOURCES.items():
        print("S019 " + json.dumps(inspect(label, url)), flush=True)
