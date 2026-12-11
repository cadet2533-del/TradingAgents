"""Read-only schema checks and fail-closed data quality decisions."""
from dataclasses import dataclass
from decimal import Decimal
import re

from . import plan
from .journal import Blocked

ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}\Z")


def number(value):
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise ValueError("invalid decimal field")
    result = Decimal(value)
    if not result.is_finite() or abs(result.adjusted()) > 60:
        raise ValueError("unsupported decimal field")
    return result


def timestamp(row):
    value = row["time"]
    if type(value) is not int or value < 0:
        raise ValueError("expected integer UTC milliseconds")
    return value


def trade(row):
    data = (row["tid"], timestamp(row), row["coin"], number(row["px"]), number(row["sz"]))
    if type(data[0]) is not int or data[0] < 0 or not isinstance(data[2], str) or min(data[3:]) <= 0:
        raise ValueError("invalid trade")
    return data


def cohort(rows, t):
    """First three distinct BTC trade keys, with no substitution for conflicts."""
    keys = {}
    for row in rows:
        signature = trade(row)
        tid, stamp, asset, *_ = signature
        if asset != "BTC" or not t - 300 * plan.SEC <= stamp < t:
            continue
        users = row.get("users")
        pair = tuple(x.lower() if isinstance(x, str) and ADDRESS.fullmatch(x) else None for x in users
                     ) if isinstance(users, list) and len(users) == 2 else (None, None)
        keys.setdefault((stamp, tid), set()).add((signature, pair))
    references = [next(iter(keys[key])) if len(keys[key]) == 1 else None
                  for key in sorted(keys)[:3]]
    accounts = list(dict.fromkeys(address for ref in references if ref for address in ref[1] if address))
    return references, accounts


def row_key(kind, row):
    if kind in ("recent", "day7", "day30"):
        tid, stamp, asset, *_ = trade(row)
        return asset, stamp, tid, row["oid"]
    return timestamp(row), row["hash"]


def unique_rows(kind, pages, window):
    lo, hi = window
    accepted = {}
    for page in pages:
        for row in page:
            stamp = timestamp(row)
            if lo <= stamp < hi:
                key = row_key(kind, row)
                if key in accepted and accepted[key] != row:
                    raise ValueError("conflicting execution or flow key")
                accepted[key] = row
    return list(accepted.values())


@dataclass(frozen=True)
class Coverage:
    """Only supplied by a reviewed source adapter with affirmative documentation."""
    ranges: tuple[tuple[int, int], ...]
    evidence: tuple[str, ...]
    final: bool

    def covers(self, lo, hi):
        if not self.final or not self.evidence or hi <= lo:
            return False
        for start, end in sorted(self.ranges):
            if start <= lo < end:
                lo = end
            if lo >= hi:
                return True
        return False


@dataclass(frozen=True)
class QueryWindow:
    lower_inclusive: bool
    upper_inclusive: bool | None

    def bounds(self, lo, hi):
        # An unknown bound uses the unadjusted request and precludes completeness.
        if lo >= hi:
            raise ValueError("empty window")
        return {"startTime": lo if self.lower_inclusive else lo - 1,
                "endTime": hi - 1 if self.upper_inclusive else hi}


def quote(data, received):
    stamp = timestamp(data)
    if data["coin"] != "BTC" or len(data["levels"]) != 2:
        raise ValueError("wrong order book")
    bids, asks = data["levels"]
    if not bids or not asks:
        return None
    bid, ask = number(bids[0]["px"]), number(asks[0]["px"])
    bsz, asz = number(bids[0]["sz"]), number(asks[0]["sz"])
    return {"verified": min(bid, ask, bsz, asz) > 0 and bid < ask and 0 <= received - stamp <= 3000,
            "source": stamp, "received": received, "age_ms": received - stamp,
            "spread": str(ask - bid), "bid_size": str(bsz), "ask_size": str(asz)}


def snapshot(data, t, received, second):
    stamp = timestamp(data)
    lo, hi = (120, 180) if second else (0, 90)
    number(data["marginSummary"]["accountValue"])
    number(data["withdrawable"])
    if not isinstance(data["assetPositions"], list):
        raise ValueError("incompatible positions")
    return t + lo * plan.SEC <= stamp < t + hi * plan.SEC and stamp <= received


def reference_result(ref, fills, coverage):
    if not ref or not all(ref[1]) or ref[1][0] == ref[1][1]:
        return "unknown"
    signature, pair = ref
    for side, address in zip(("B", "A"), pair):
        rows = [r for r in fills.get(address, ()) if r["tid"] == signature[0]]
        if any(trade(row) == signature and row["side"] == side for row in rows):
            continue
        if rows or coverage.get(address, Coverage((), (), False)).covers(signature[1], signature[1] + 1):
            return "failed"
        return "unknown"
    return "verified"


@dataclass(frozen=True)
class Position:
    size: Decimal
    unrealized: Decimal
    unit: Decimal


@dataclass(frozen=True)
class Equity:
    time: int
    currency: str
    value: Decimal
    unit: Decimal
    positions: dict[str, Position]
    source_post_event: bool
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class Event:
    """Documented, normalized movement. Money is signed, in the equity currency."""
    time: int
    key: str
    currency: str
    money: Decimal
    unit: Decimal
    asset: str | None = None
    size: Decimal = Decimal(0)


def reconcile(first, last, flows, t):
    unknown = lambda reason: {"result": "unknown", "reason": reason}
    if not first or not last:
        return unknown("missing comparable snapshot")
    a, b = first.time, last.time
    if not (t <= a < t + 90_000 and t + 120_000 <= b < t + 180_000 and
            first.source_post_event and last.source_post_event and first.evidence and last.evidence and
            first.currency and first.currency == last.currency):
        return unknown("snapshot boundary, scope or currency unverified")
    if set(flows) != set(plan.PRIORITY):
        return unknown("required flow unavailable")
    for covered, _ in flows.values():
        if not covered.covers(a + 1, b + 1):
            return unknown("coverage or finality unverified across (s0,s1]")
    positions = {}
    money = Decimal(0)
    units = [first.unit, last.unit]
    keys = set()
    for _, events in flows.values():
        for event in events:
            if not a < event.time <= b:
                continue
            if not event.key or event.key in keys or event.currency != first.currency:
                return unknown("event identity, double counting or currency unverified")
            keys.add(event.key)
            money += event.money
            units.append(event.unit)
            if event.asset is not None:
                positions[event.asset] = positions.get(event.asset, Decimal(0)) + event.size
            elif event.size:
                return unknown("unclassified position movement")
    zero = Position(Decimal(0), Decimal(0), Decimal(1))
    for asset in sorted(set(first.positions) | set(last.positions) | set(positions)):
        p0, p1 = first.positions.get(asset, zero), last.positions.get(asset, zero)
        if p1.size - p0.size != positions.get(asset, 0):
            return {"result": "failed", "reason": "position quantities do not reconcile"}
        money += p1.unrealized - p0.unrealized
        if asset in first.positions:
            units.append(p0.unit)
        if asset in last.positions:
            units.append(p1.unit)
    if any(not unit.is_finite() or unit <= 0 for unit in units):
        return unknown("rounding unit unavailable")
    limit = sum(units) / 2
    residual = last.value - first.value - money
    return {"result": "failed" if abs(residual) > limit else "verified",
            "residual": str(residual), "tolerance": str(limit), "currency": first.currency}


def metric(expected, threshold, results=(), blocked=None, any_failure=False, evidence_refs=()):
    counts = dict.fromkeys(("verified", "failed", "unknown", "not_attempted"), 0)
    for result in results:
        counts[result] += 1
    counts["not_attempted"] += expected - sum(counts.values())
    if counts["not_attempted"] < 0:
        raise Blocked("quality denominator exceeded")
    if blocked:
        status, reason = "BLOCKED", blocked
    elif (any_failure and counts["failed"]) or expected - counts["failed"] < threshold:
        status, reason = "FAIL", "confirmed violation or target impossible"
    elif counts["verified"] >= threshold:
        status, reason = "PASS", "target reached"
    else:
        status, reason = "INCONCLUSIVE", "insufficient verified observations"
    return {"status": status, "reason": reason, "expected": expected,
            **counts, "evidence_refs": list(evidence_refs)}
