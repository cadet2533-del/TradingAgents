"""Sequential runner. The caller supplies verified admission and source contracts."""
from dataclasses import dataclass
from decimal import InvalidOperation
from email.utils import parsedate_to_datetime
import json
import re
import resource
import shutil
import signal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import plan, quality
from .journal import Blocked, atomic, digest, encode


@dataclass(frozen=True)
class Admission:
    network: str | None
    local_read_and_retention: str | None
    retention_enforcement: str | None
    free_quota: str | None
    zero_paid_overrun: str | None
    persistent_storage: str | None
    resource_limits: str | None
    clock_sync: str | None

    def missing(self):
        return [name for name, evidence in vars(self).items() if not evidence]


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes
    retry_after: str | None = None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ReadOnlyHTTP:
    """One HTTP request, without redirects, automatic retries or authentication."""
    def __init__(self, urls):
        if set(urls) != {job.name for job in plan.DOC_JOBS} or any(urls[k] != v for k, v in plan.DOCS.items()):
            raise Blocked("documentation routes must be frozen")
        for url in urls.values():
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc not in
                    {"hyperliquid.gitbook.io", "hyperliquid.xyz", "hyperfoundation.org"} or
                    parsed.query or parsed.fragment):
                raise Blocked("unapproved documentation URL")
        self.urls = dict(urls)
        self.opener = build_opener(NoRedirect())

    def __call__(self, job, query, timeout):
        url = self.urls[job.name] if job.kind == "doc" else plan.API
        if job.kind != "doc" and query.get("type") != plan.TYPES[job.kind]:
            raise Blocked("non-approved endpoint type")
        payload = None if job.kind == "doc" else encode(query)
        request = Request(url, data=payload, headers={
            "User-Agent": "TradingAgents-data-quality-audit/002", "Accept-Encoding": "identity",
            "Content-Type": "application/json",
        })

        def expired(*_):
            raise TimeoutError("exchange deadline")

        handler = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, timeout / 1000)
        try:
            try:
                response = self.opener.open(request, timeout=timeout / 1000)
            except HTTPError as exc:
                response = exc
            with response:
                body = response.read(plan.BODY_LIMIT + 1)
                return Reply(response.code, body, response.headers.get("Retry-After"))
        except URLError as exc:
            if isinstance(exc.reason, (TimeoutError, ConnectionError)):
                raise ConnectionError("temporary network error") from exc
            raise Blocked("unclassified access or network error") from exc
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, handler)


def enforce_process_memory_limit():
    """Cap virtual memory at or below 256 MiB before a dedicated process admits."""
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    limits = [n for n in (soft, hard, plan.STORAGE_LIMIT) if n != resource.RLIM_INFINITY]
    ceiling = min(limits)
    resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))


class ReceiptStore:
    """Controlled local receipts. Independent TTL enforcement is a prerequisite."""
    def __init__(self, directory, ttl_ms):
        if not 0 < ttl_ms <= plan.DAY:
            raise Blocked("raw response TTL out of bounds")
        self.directory = directory
        self.ttl_ms = ttl_ms
        self.directory.mkdir(mode=0o700, exist_ok=True)

    def put(self, number, reply, received, started=None):
        if len(reply.body) > plan.BODY_LIMIT:
            raise Blocked("response exceeds 2 MiB")
        used = sum(path.stat().st_size for path in self.directory.iterdir() if path.is_file())
        if (used + len(reply.body) + 4096 > plan.STORAGE_LIMIT - 8 * 1024**2 or
                shutil.disk_usage(self.directory).free < plan.BODY_LIMIT + 8 * 1024**2):
            raise Blocked("insufficient storage for checkpoint")
        # No duplication or encoding overhead for the body. The atomic envelope
        # binds status and time to the body for recovery after a crash.
        header = {"received": received, "started": started, "expires": received + self.ttl_ms,
                  "status": reply.status,
                  "retry_after": reply.retry_after, "sha256": digest(reply.body), "bytes": len(reply.body)}
        atomic(self.directory / str(number), encode(header) + reply.body)
        return header

    def get(self, number, now):
        path = self.directory / str(number)
        if not path.exists():
            return None
        with path.open("rb") as stream:
            meta = json.loads(stream.readline(4096))
            if now >= meta["expires"]:
                path.unlink()
                return None
            body = stream.read(plan.BODY_LIMIT + 1)
        if len(body) != meta["bytes"] or digest(body) != meta["sha256"]:
            raise Blocked("receipt integrity failure")
        return meta, body


class UncertifiedSource:
    """Defaults for observations when the source has made no coverage guarantee."""
    def bounds(self, kind, window):
        return quality.QueryWindow(True, None).bounds(*window)

    def continuation(self, job, replies, window):
        return None

    def coverage(self, job, replies, window):
        return quality.Coverage((), (), False)

    def equity(self, snapshot):
        return None

    def events(self, kind, records):
        return None


def retry_delay(header, received):
    if header is None:
        return None
    if re.fullmatch(r"[0-9]{1,6}", header):
        delay = int(header) * plan.SEC
    else:
        try:
            stamp = parsedate_to_datetime(header)
            if stamp.tzinfo is None:
                return None
            delay = int(stamp.timestamp() * 1000) - received
        except (ValueError, OverflowError, TypeError):
            return None
    return delay if 0 <= delay <= 10 * plan.SEC else None


def validate_body(job, body):
    if not body or job.kind == "doc":
        return
    value = json.loads(body)
    if job.kind == "book":
        quality.timestamp(value)
        if value["coin"] != "BTC" or not isinstance(value["levels"], list) or len(value["levels"]) != 2:
            raise ValueError("incompatible order book schema")
    elif job.kind == "snap":
        quality.timestamp(value)
        quality.number(value["marginSummary"]["accountValue"])
        quality.number(value["withdrawable"])
        if not isinstance(value["assetPositions"], list):
            raise ValueError("incompatible snapshot schema")
    elif not isinstance(value, list):
        raise ValueError("incompatible list response schema")
    elif job.kind == "feed":
        for row in value:
            quality.trade(row)
    elif job.kind in plan.FLOWS:
        for row in value:
            quality.row_key(job.kind, row)


class Executor:
    def __init__(self, journal, receipts, transport, wait_until, source, weight, weight_limit):
        self.j = journal
        self.receipts = receipts
        self.transport = transport
        self.wait_until = wait_until
        self.source = source
        self.weight = weight
        self.weight_limit = weight_limit

    @property
    def state(self):
        return self.j.state

    def admit(self, evidence, offline_checks):
        if self.state["preflight"]:
            # Admission still has to hold after resume.
            if evidence.missing() or self.state["preflight"] != vars(evidence):
                self.j.stop("admission evidence missing or changed")
                return False
            return not self.state["halt"]
        if self.state["halt"]:
            return False
        if evidence.missing() or self.j.now() >= self.state["network_from"]:
            self.j.stop("preflight admission missing: " + ", ".join(evidence.missing()))
            return False
        try:
            passed = offline_checks()
        except Exception:
            self.j.stop("mandatory offline preflight raised an exception")
            return False
        if not passed or self.j.now() >= self.state["network_from"]:
            self.j.stop("mandatory offline preflight failed or exceeded its time budget")
            return False
        self.state["preflight"] = vars(evidence)
        self.j.save()
        return True

    def attempts(self, job):
        return [a for a in self.state["attempts"] if a["key"] == job.key]

    def skip(self, job, reason):
        row = self.state["rows"][job.key]
        if row["status"] == "not_attempted":
            row["reason"] = reason
            self.j.save()

    def finish(self, item, meta):
        item.update(meta)
        code = item.get("status")
        stop = None
        if item["key"] == plan.FEED.key and not item["retry"] and item.get("started") is not None:
            self.state["t"] = item["started"]
        if code in {401, 402, 403, 451}:
            stop = "access refused or payment required"
        elif code == 429:
            prior = sum(a.get("status") == 429 for a in self.state["attempts"])
            delay = retry_delay(item.get("retry_after"), item["received"])
            if prior > 1 or delay is None:
                stop = "repeated 429 or invalid Retry-After"
            else:
                item["retry_at"] = item["received"] + delay
                if item["retry_at"] + plan.TIMEOUT > self.state["network_until"]:
                    stop = "rate-limit wait exceeds network phase"
        elif code in {408, 500, 502, 503, 504}:
            item["retry_at"] = item["received"] + 2000
        self.state["rows"][item["key"]] = {
            "status": "attempt_unknown" if code == "attempt_unknown" else "unavailable",
            "reason": "response awaiting validation" if code == 200 else "attempt outcome: " + str(code),
        }
        if stop:
            self.j.stop(stop)
        else:
            self.j.save()

    def accept(self, item, meta, body):
        self.finish(item, meta)
        if meta["status"] == 200:
            try:
                validate_body(plan.BY_KEY[item["key"]], body)
            except (ValueError, KeyError, TypeError, InvalidOperation):
                self.j.stop("incompatible mandatory response schema")

    def recover(self):
        for item in self.state["attempts"]:
            if item["status"] != "reserved":
                continue
            receipt = self.receipts.get(item["n"], self.j.now())
            if receipt is None:
                self.finish(item, {"status": "attempt_unknown", "received": self.j.now(),
                                   "retry_at": self.j.now() + 2000})
                if item["key"] == plan.FEED.key and not item["retry"]:
                    self.j.stop("first BTC request start could not be recovered")
            else:
                self.accept(item, *receipt)

    def send(self, job, query, until, slot=None):
        """Reserve before sending. Returns whether a new HTTP attempt was made."""
        if plan.BY_KEY.get(job.key) != job:
            raise Blocked("operation outside frozen plan")
        now = self.j.now()
        if self.state["halt"] or not self.state["preflight"] or self.state["status"] != "RUNNING":
            return False
        if job.kind != "doc" and not self.state["docs"]:
            raise Blocked("API access before documentation validation")
        if job.kind != "doc" and query.get("type") != plan.TYPES[job.kind]:
            raise Blocked("operation does not match route")
        if job.kind not in {"doc", "feed", "book"}:
            accounts = self.state["cohort"] or []
            if job.index >= len(accounts) or query.get("user") != accounts[job.index]:
                raise Blocked("address not in frozen cohort")
        previous = self.attempts(job)
        retry = bool(previous)
        log = self.state["attempts"]
        if any(a["status"] == "reserved" for a in log):
            raise Blocked("in-flight attempt has not been recovered")
        if len(previous) > 1 or (retry and ("retry_at" not in previous[0] or query != previous[0]["query"])):
            return False
        used_retries = sum(a["retry"] for a in log)
        if len(log) >= plan.TOTAL_LIMIT or (retry and used_retries >= plan.RETRY_LIMIT):
            self.skip(job, "attempt budget exhausted")
            return False
        if not retry and len(log) - used_retries >= plan.FIRST_LIMIT:
            self.skip(job, "first-attempt budget exhausted")
            return False
        ready = self.state["network_from"]
        if log:
            ready = max(ready, (log[-1].get("started") or log[-1]["sent"]) + plan.SEC)
        for attempt in log:
            if attempt.get("status") == 429:
                ready = max(ready, attempt.get("retry_at", now))
        if retry:
            ready = max(ready, previous[0]["retry_at"])
        until = min(until, self.state["network_until"])
        if max(now, ready) + plan.TIMEOUT > until:
            return False
        weight = self.weight(job, query)
        if not isinstance(weight, int) or weight <= 0 or weight > self.weight_limit:
            raise Blocked("route weight unverified")
        if sum(a["weight"] for a in log
               if max(now, ready) - (a.get("started") or a["sent"]) <= plan.MIN) + weight > self.weight_limit:
            self.skip(job, "documented rate weight would be exceeded")
            return False
        if ready > now:
            self.wait_until(ready)
        sent = self.j.now()
        if sent < ready or sent + plan.TIMEOUT > until:
            return False
        if job == plan.FEED and self.state["t"] is None and self.state["network_until"] - sent < 5 * plan.MIN:
            self.skip(job, "less than five network minutes left")
            return False
        item = {"n": len(log) + 1, "key": job.key, "query": query,
                "retry": retry, "weight": weight, "sent": sent, "slot": slot, "status": "reserved"}
        log.append(item)
        self.j.save()
        started = self.j.now()
        if (started > sent + 1000 or started + plan.TIMEOUT > until or
                (job == plan.FEED and not retry and self.state["network_until"] - started < 5 * plan.MIN)):
            self.finish(item, {"status": "attempt_unknown", "received": started})
            return False
        try:
            reply = self.transport(job, query, plan.TIMEOUT)
            received = self.j.now()
            if received > min(started + plan.TIMEOUT, until):
                self.finish(item, {"status": "attempt_unknown", "started": started, "received": received})
            else:
                self.accept(item, self.receipts.put(item["n"], reply, received, started), reply.body)
        except (TimeoutError, ConnectionError):
            now = self.j.now()
            self.finish(item, {"status": "attempt_unknown", "started": started,
                               "received": now, "retry_at": now + 2000})
        return True

    def response(self, job):
        for item in reversed(self.attempts(job)):
            if item["status"] == 200:
                receipt = self.receipts.get(item["n"], self.j.now())
                if receipt is None:
                    raise Blocked("committed body unavailable or expired")
                if receipt[0]["sha256"] != item["sha256"]:
                    raise Blocked("receipt and journal disagree")
                if job.kind == "doc":
                    return receipt[1], item["received"]
                if not receipt[1]:
                    return None, item["received"]
                return json.loads(receipt[1]), item["received"]
        return None, None

    def mark(self, job, status, reason, **metadata):
        self.state["rows"][job.key] = {"status": status, "reason": reason, **metadata}
        self.j.save()

    def request(self, job, query, until, slot=None, allow_retry=True):
        if not self.attempts(job):
            self.send(job, query, until, slot)
        if allow_retry and self.attempts(job):
            first = self.attempts(job)[0]
            if job.kind == "book" and first["slot"] != slot:
                return
            # One retry of the same operation. send() also checks its original query.
            if first.get("retry_at") is not None:
                self.send(job, query, until, slot)

    def verify_docs(self, cache, check_current):
        evidence = {}
        for job in plan.DOC_JOBS:
            if job.name in cache:
                evidence[job.name] = cache[job.name]
                self.skip(job, "using verified cached copy")
                continue
            self.request(job, {}, self.state["network_until"])
            if self.state["halt"]:
                return False
            data, _ = self.response(job)
            if data is None:
                break
            evidence[job.name] = data
            self.mark(job, "complete", "documentation received")
        confirmation = check_current(evidence) if len(evidence) == 3 else None
        if not confirmation:
            self.j.stop("current source terms or request weights unverified")
            return False
        self.state["docs"] = confirmation
        self.j.save()
        return True

    def snapshot_cell(self, candidates, start, end):
        accounts = self.state["cohort"] or []
        eligible = candidates[:len(accounts)]
        for job in eligible:
            if not self.attempts(job):
                attempt = job
                break
        else:
            attempt = next((job for job in eligible if len(self.attempts(job)) == 1 and
                            self.attempts(job)[0].get("retry_at", end) + plan.TIMEOUT <= end), None)
        if attempt:
            self.send(attempt, {"type": "clearinghouseState", "user": accounts[attempt.index]}, end, start)

    def windows(self):
        for start, work in plan.live_cells(self.state["t"]):
            if self.state["halt"]:
                return
            end = start + plan.CELL
            if self.j.now() + plan.TIMEOUT > end:
                if isinstance(work, plan.Job):
                    self.skip(work, "book slot elapsed or collided")
                continue
            self.wait_until(start)
            if isinstance(work, plan.Job):
                self.request(work, {"type": "l2Book", "coin": "BTC"}, end, start)
                self.skip(work, "book slot elapsed or collided")
            else:
                self.snapshot_cell(plan.S0 if work == "s0" else plan.S1, start, end)
        for job in (*plan.S0, *plan.S1):
            self.skip(job, "snapshot window elapsed or cohort slot unfilled")

    def get_pages(self, kind, i):
        pages = []
        for page in range(2):
            job = plan.Job(kind, kind, i, page)
            data, received = self.response(job)
            if data is not None:
                if not isinstance(data, list):
                    raise Blocked("incompatible flow schema")
                pages.append((data, received))
        return pages

    def tail(self):
        t = self.state["t"]
        self.wait_until(t + 180 * plan.SEC)
        for job in plan.TAIL:
            if self.state["halt"] or self.j.now() + plan.TIMEOUT > self.state["network_until"]:
                return
            if job.index >= len(self.state["cohort"]):
                self.skip(job, "frozen cohort has no address at this index")
                continue
            query = {"type": plan.TYPES[job.kind], "user": self.state["cohort"][job.index]}
            if job.kind in plan.FLOWS:
                window = plan.interval(t, job.kind)
                query.update(self.source.bounds(job.kind, window))
                if job.kind in ("recent", "day7", "day30"):
                    query["aggregateByTime"] = False
                if job.page:
                    pages = self.get_pages(job.kind, job.index)
                    first_job = plan.Job(job.kind, job.kind, job.index)
                    proof = self.source.coverage(first_job, pages, window) if pages else None
                    continuation = (self.source.continuation(job, pages, window)
                                    if proof and not proof.covers(*window) else None)
                    if not continuation:
                        self.skip(job, "no documented safe continuation")
                        continue
                    if set(continuation) - {"startTime", "endTime", "cursor"}:
                        raise Blocked("continuation changes scope")
                    next_query = query | continuation
                    if not query["startTime"] <= next_query["startTime"] <= next_query["endTime"] <= query["endTime"]:
                        raise Blocked("continuation exceeds frozen window")
                    if ("cursor" not in continuation and job.kind in {"recent", "day7", "day30"}
                            and pages[0][0] and next_query["startTime"] > max(
                                quality.timestamp(row) for row in pages[0][0]
                            )):
                        self.skip(job, "time-only continuation would skip boundary collisions")
                        continue
                    query = next_query
            self.request(job, query, self.state["network_until"])

    def collect(self, evidence, offline_checks, cached_docs, check_current):
        try:
            if not self.admit(evidence, offline_checks):
                return
            self.recover()
            if self.state["halt"] or self.state["status"] != "RUNNING":
                return
            self.wait_until(self.state["network_from"])
            if self.j.now() >= self.state["network_until"]:
                return
            if not self.state["docs"] and not self.verify_docs(cached_docs, check_current):
                return
            if self.state["t"] is None:
                if self.state["network_until"] - self.j.now() < 5 * plan.MIN:
                    self.skip(plan.FEED, "less than five network minutes left")
                    return
                end = self.j.now() + plan.CELL
                self.request(plan.FEED, {"type": "recentTrades", "coin": "BTC"}, end)
            if self.state["t"] is None:
                return
            if len(self.attempts(plan.FEED)) == 1 and self.attempts(plan.FEED)[0].get("retry_at"):
                self.request(plan.FEED, {"type": "recentTrades", "coin": "BTC"},
                             self.state["t"] + plan.CELL)
            feed, _ = self.response(plan.FEED)
            if self.state["cohort"] is None:
                if feed is not None and not isinstance(feed, list):
                    raise Blocked("incompatible feed schema")
                _, accounts = quality.cohort(feed or [], self.state["t"])
                self.state["cohort"] = accounts
                self.j.save()
            self.windows()
            if not self.state["halt"]:
                self.tail()
        except (Blocked, ValueError, KeyError, TypeError, InvalidOperation, OSError):
            # No exception body is public: it might contain an address or provider response.
            self.j.stop("mandatory collection control or response schema failed")

    def analyse(self):
        if not self.state["halt"]:
            self.wait_until(self.state["network_until"])
        try:
            return self.analyse_available()
        except (Blocked, ValueError, KeyError, TypeError, InvalidOperation, OSError):
            self.j.stop("mandatory analysis control or response schema failed")
            return self.blocked_metrics()

    def blocked_metrics(self):
        reason = self.state["halt"] or "mandatory analysis deadline"
        return {name: quality.metric(n, target, blocked=reason)
                for name, n, target in (("reference", 3, 3), ("accounts", 6, 5),
                                        ("book", 12, 10), ("capital", 6, 5))}

    def analyse_available(self):
        if self.j.now() >= self.state["analysis_until"]:
            return self.blocked_metrics()
        t = self.state["t"]
        if t is None:
            return self.blocked_metrics() if self.state["halt"] else {
                name: quality.metric(n, target) for name, n, target in
                (("reference", 3, 3), ("accounts", 6, 5), ("book", 12, 10), ("capital", 6, 5))
            }
        feed, _ = self.response(plan.FEED)
        refs, cohort = quality.cohort(feed or [], t)
        if cohort != self.state["cohort"]:
            raise Blocked("frozen cohort mismatch")
        if feed is not None:
            self.mark(plan.FEED, "complete" if feed else "empty_unknown", "received cohort source")
        blocked = self.state["halt"]
        fills, coverage, accounts, capital, quotes = {}, {}, [], [], []
        streams = {kind: [] for kind in plan.FLOWS}
        for i, address in enumerate(cohort):
            self.check_analysis_time()
            snapshots, observed, flows = {}, {}, {}
            for second, job in ((False, plan.S0[i]), (True, plan.S1[i])):
                data, received = self.response(job)
                valid = data is not None and quality.snapshot(data, t, received, second)
                snapshots[second] = self.source.equity(data) if valid else None
                observed[job.name] = valid
                if received is not None:
                    self.mark(job, "complete" if valid else "unavailable", "snapshot source-time check",
                              source=data.get("time") if data else None, received=received)
            portfolio_job = plan.Job("portfolio", "portfolio", i)
            portfolio, received = self.response(portfolio_job)
            if portfolio is not None:
                if not isinstance(portfolio, list):
                    raise Blocked("incompatible portfolio schema")
                self.mark(portfolio_job, "complete" if portfolio else "empty_unknown",
                          "portfolio observation only", received=received)
            for kind in plan.FLOWS:
                self.check_analysis_time()
                job = plan.Job(kind, kind, i)
                window = plan.interval(t, kind)
                pages = self.get_pages(kind, i)
                try:
                    rows = quality.unique_rows(kind, [rows for rows, _ in pages], window)
                except ValueError:
                    # Do not mix a conflicted page with other valid observations.
                    self.mark(job, "unavailable", "conflicting event key or malformed timestamp")
                    streams[kind].append("failed")
                    continue
                proof = self.source.coverage(job, pages, window) if pages else quality.Coverage((), (), False)
                complete = proof.covers(*window)
                observed[kind] = bool(rows) or complete
                streams[kind].append("verified" if observed[kind] else "unknown")
                if kind == "recent":
                    fills[address], coverage[address] = rows, proof
                events = self.source.events(kind, rows)
                if events is not None and kind in plan.PRIORITY:
                    flows[kind] = proof, events
                for page in range(2):
                    page_job = plan.Job(kind, kind, i, page)
                    if any(a["status"] == 200 for a in self.attempts(page_job)):
                        status = ("complete" if rows else "confirmed_zero") if complete else (
                            "truncated" if rows else "empty_unknown")
                        self.mark(page_job, status, "interval coverage", window=list(window),
                                  records=len(rows), coverage=proof.evidence)
            accounts.append("verified" if all(observed.get(key) for key in ("s0", "s1", *plan.PRIORITY))
                            else "unknown")
            capital.append(quality.reconcile(snapshots[False], snapshots[True], flows, t))
        for job in plan.BOOKS:
            self.check_analysis_time()
            data, received = self.response(job)
            if data is None:
                quotes.append("unknown" if self.attempts(job) else "not_attempted")
            else:
                obs = quality.quote(data, received)
                valid = bool(obs and obs.pop("verified"))
                if obs:
                    obs["first_after_reference"] = [
                        i for i, ref in enumerate(refs) if ref and ref[0][1] <= obs["source"] and
                        not any(i in item.get("quote", {}).get("first_after_reference", [])
                                for item in self.state["rows"].values())
                    ]
                quotes.append("verified" if valid else "failed")
                self.mark(job, "complete" if valid else "unavailable", "observed book",
                          quote=obs or {}, slot=t + job.index * 10 * plan.SEC)
        reference = [quality.reference_result(ref, fills, coverage) for ref in refs]
        metrics = {
            "reference": quality.metric(3, 3, reference, blocked, evidence_refs=("flow/recent",)),
            "accounts": quality.metric(6, 5, accounts, blocked, evidence_refs=("snapshots", "flows")),
            "book": quality.metric(12, 10, quotes, blocked, evidence_refs=("book",)),
            "capital": quality.metric(6, 5, [row["result"] for row in capital], blocked,
                                      any_failure=True, evidence_refs=("capital_pairs",)),
        }
        self.state["capital_pairs"] = capital + [
            {"result": "not_attempted", "reason": "empty planned cohort slot"}
            for _ in range(6 - len(capital))
        ]
        self.state["streams"] = {k: quality.metric(6, 5, v, blocked) for k, v in streams.items()}
        self.j.save()
        return metrics

    def check_analysis_time(self):
        if self.j.now() >= self.state["analysis_until"]:
            raise Blocked("analysis phase expired")

    def finalize(self, metrics):
        if self.j.now() >= self.state["until"]:
            return
        if not self.state["halt"] and self.j.now() < self.state["analysis_until"]:
            self.wait_until(self.state["analysis_until"])
        if self.j.now() >= self.state["until"]:
            return
        if self.state["status"] != "RUNNING" and not self.state["halt"]:
            return
        attempts = self.state["attempts"]
        verified = sum(a["status"] != "reserved" and
                       (a["status"] != 200 or bool(a.get("sha256"))) for a in attempts)
        metrics["integrity"] = quality.metric(len(attempts), len(attempts),
                                               ["verified"] * verified, self.state["halt"],
                                               evidence_refs=("journal",))
        if any(row["reason"] == "conflicting event key or malformed timestamp"
               for row in self.state["rows"].values()) and not self.state["halt"]:
            metrics["integrity"]["status"] = "FAIL"
            metrics["integrity"]["reason"] = "conflicting source records"

        self.state["resources"] = {
            "http_attempts": len(attempts), "retries": sum(a["retry"] for a in attempts),
            "received_bytes": sum(a.get("bytes", 0) for a in attempts),
            "charged_weight": sum(a["weight"] for a in attempts),
            "elapsed_ms": self.j.now() - self.state["start"],
        }
        self.state["metrics"] = metrics
        order = ["PASS", "INCONCLUSIVE", "FAIL", "BLOCKED"]
        self.state["status"] = max((metric["status"] for metric in metrics.values()), key=order.index)
        for row in self.state["rows"].values():
            if row["reason"] == "pending":
                row["reason"] = self.state["halt"] or "not reached in the allowed window"
        self.j.save()
