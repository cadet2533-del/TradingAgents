"""Immutable request inventory and UTC schedule (integer milliseconds)."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

REVISION = "8b274d45bcc607585c7c7117eded38770cae7d16"
SEC = 1000
MIN = 60 * SEC
DAY = 24 * 60 * MIN
CELL = 5 * SEC
TIMEOUT = 4 * SEC
BODY_LIMIT = 2 * 1024**2
STORAGE_LIMIT = 256 * 1024**2
FIRST_LIMIT = 94
RETRY_LIMIT = 18
TOTAL_LIMIT = 112
API = "https://api.hyperliquid.xyz/info"
DOC_ROOT = "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api"
DOCS = {"info": f"{DOC_ROOT}/info-endpoint", "limits": f"{DOC_ROOT}/rate-limits-and-user-limits"}
TYPES = {
    "feed": "recentTrades", "book": "l2Book", "snap": "clearinghouseState",
    "recent": "userFillsByTime", "day7": "userFillsByTime", "day30": "userFillsByTime",
    "funding": "userFunding", "ledger": "userNonFundingLedgerUpdates", "portfolio": "portfolio",
}


@dataclass(frozen=True)
class Job:
    name: str
    kind: str
    index: int = 0
    page: int = 0

    @property
    def key(self):
        return f"{self.name}/{self.index}/{self.page}"


DOC_JOBS = tuple(Job(name, "doc") for name in ("terms", "info", "limits"))
FEED = Job("feed", "feed")
BOOKS = tuple(Job("book", "book", i) for i in range(12))
S0 = tuple(Job("s0", "snap", i) for i in range(6))
S1 = tuple(Job("s1", "snap", i) for i in range(6))
PRIORITY = ("recent", "funding", "ledger")
FLOWS = (*PRIORITY, "day7", "day30")


def circle(kind, page=0):
    return tuple(Job(kind, kind, i, page) for i in range(6))


TAIL = (
    *(j for page in range(2) for kind in PRIORITY for j in circle(kind, page)),
    *circle("portfolio"),
    *(j for kind in ("day7", "day30") for page in range(2) for j in circle(kind, page)),
)
JOBS = (*DOC_JOBS, FEED, *BOOKS, *S0, *S1, *TAIL)
BY_KEY = {job.key: job for job in JOBS}
PLAN_HASH = sha256(json.dumps(
    [REVISION, list(BY_KEY), CELL, TIMEOUT, FIRST_LIMIT, RETRY_LIMIT, TOTAL_LIMIT],
    separators=(",", ":"),
).encode()).hexdigest()


def interval(t, kind):
    if kind == "recent":
        return t - 300 * SEC, t + 180 * SEC
    if kind in ("funding", "ledger"):
        return t - DAY, t + 180 * SEC
    midnight = t - t % DAY
    start = midnight - {"day7": 7, "day30": 30}[kind] * DAY
    return start, start + DAY


def live_cells(t):
    """Fixed book cells, dynamic work in the other cells. No catch-up."""
    for offset in range(0, 180 * SEC, CELL):
        if offset == 0:
            continue
        if offset < 120 * SEC and offset % (10 * SEC):
            yield t + offset, BOOKS[offset // (10 * SEC)]
        elif 30 * SEC <= offset < 90 * SEC:
            yield t + offset, "s0"
        elif offset >= 120 * SEC:
            yield t + offset, "s1"


def utc(ms):
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)).isoformat()
