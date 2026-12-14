"""One fixed GET in a fresh process. Protect attempts with exclusive reservations."""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import signal
import ssl
import time
from datetime import datetime, UTC
from urllib.request import build_opener, HTTPSHandler, HTTPErrorProcessor, Request
from urllib.error import URLError

ORIGIN = "https://www.ecb.europa.eu"
URLS = {k: ORIGIN + path for k, path in {
    "robots": "/robots.txt",
    "terms": "/services/using-our-site/disclaimer/html/index.en.html",
    "guide": "/home/html/rss.en.html",
    "rss": "/rss/press.html",
    "release": "/press/pr/date/2025/html/ecb.pr251219_2~d6c5782aae.en.html",
}.items()}
LIMIT = 2 * 1024**2
AGENT = "TradingLab010/1.0"
ROOT = Path(__file__).resolve().parent


def utc():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def save(name, value):
    with (ROOT / name).open("x", encoding="utf-8") as file:
        json.dump(value, file, indent=2, allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())


class DirectResponse(HTTPErrorProcessor):
    # Return every status directly. Never invoke redirect/auth/retry handlers.
    def http_response(self, request, response):
        return response

    https_response = http_response


def alarm(*_):
    raise TimeoutError()


def field(headers, key, pattern):
    values = headers.get_all(key, [])
    if len(values) == 1 and re.fullmatch(pattern, values[0], re.ASCII):
        return values[0]
    return None


def headers_of(r):
    h = r.headers
    stamp = r"[A-Za-z0-9 ,:+-]{1,48}"
    return dict(status=r.status, content_type=field(h, "Content-Type", r'[a-zA-Z0-9.+/; ="_-]{1,100}'),
                content_encoding=field(h, "Content-Encoding", r"[a-zA-Z0-9-]{1,24}"),
                content_length=field(h, "Content-Length", r"[0-9]{1,16}"),
                date=field(h, "Date", stamp), last_modified=field(h, "Last-Modified", stamp),
                etag=field(h, "ETag", r'(?:W/)?"[a-zA-Z0-9._:+/-]{1,128}"'),
                age=field(h, "Age", r"[0-9]{1,16}"),
                retry_after=field(h, "Retry-After", stamp))


def receive(key, parse):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    signal.signal(signal.SIGALRM, alarm)
    url = URLS[key]
    if not (ROOT / "admission-03.json").is_file():
        raise SystemExit("missing admission")
    for previous in URLS:
        if previous == key:
            break
        if json.loads((ROOT / (previous + ".json")).read_text())["result"] != "OK":
            raise SystemExit("previous check did not succeed")
    if key in ("rss", "release") and not (ROOT / "RIGHTS.md").is_file():
        raise SystemExit("missing rights review")
    client = build_opener(HTTPSHandler(context=ssl.create_default_context()), DirectResponse())
    req = Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"}, method="GET")
    record = dict(key=key, url=url, method="GET", reserved_utc=utc())
    save(key + ".reserved.json", record)
    record.update(result="BLOCKED", status=None, parsing="NOT RUN", complete=False)
    start = time.monotonic_ns()
    record["start_utc"] = utc()
    stage = "connect"
    try:
        try:
            signal.setitimer(signal.ITIMER_REAL, 20)
            with client.open(req, timeout=19) as r:
                record["headers_utc"] = utc()
                record.update(headers_of(r))
                stage = "body"
                data = r.read(LIMIT + 1)
                record["end_utc"] = utc()
                end = time.monotonic_ns()
                record["bytes_read"] = len(data)
                record["sha256_read"] = hashlib.sha256(data).hexdigest()
                n = record["content_length"]
                if r.geturl() != url:
                    record["reason"] = "unexpected_url"
                elif len(data) > LIMIT:
                    record["reason"] = "oversize_prefix_only"
                elif "Content-Length" in r.headers and (n is None or int(n) != len(data)):
                    record["reason"] = "length_mismatch"
                elif r.headers.get("Content-Encoding", "identity").lower() != "identity":
                    record["reason"] = "unexpected_encoding"
                else:
                    record["complete"] = True
                    if r.status != 200:
                        record["reason"] = "http_status"
                    elif not record["content_type"]:
                        record["reason"] = "missing_or_unsupported_content_type"
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if "end_utc" not in record:
                record["end_utc"] = utc()
                end = time.monotonic_ns()
            record["duration_ns"] = end - start
        if "reason" not in record:
            stage = "parse"
            record["parsing"] = "FAIL"
            media = record["content_type"].split(";")[0].strip().lower()
            record["fields"] = parse(key, data, media)
            record.update(parsing="OK", result="OK")
    except Exception as exc:
        record.update(reason=stage, error_type=type(exc).__name__)
        if isinstance(exc, URLError):
            record["cause_type"] = type(exc.reason).__name__
            match = re.search(r"Tunnel connection failed: ([0-9]{3})", str(exc.reason))
            if match:
                record["proxy_status"] = int(match[1])
        if stage == "parse":
            record["result"] = "FAIL"
    record.update(finished_utc=utc(), process_cpu_ns=time.process_time_ns(),
                  peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    save(key + ".json", record)
    print(json.dumps(record))
    if record["result"] != "OK":
        raise SystemExit(1)
