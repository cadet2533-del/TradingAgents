"""Probe two historical UTC days for the six original accounts, with a fixed request budget."""
import gzip
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .probe import HL, encode, fetch


def main():
    directory = Path(sys.argv[1])
    with gzip.open(directory/"responses.json.gz", "rt", encoding="utf-8") as f:
        original = json.load(f)
    evidence = {}
    for i in range(6):
        account = original[f"hl_{i}_fills"]["request"]["user"]
        for day in ("2026-11-10", "2026-12-03"):
            date = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            start = int(date.timestamp() * 1000)
            end = int((date + timedelta(days=1)).timestamp() * 1000) - 1
            fetch(evidence, f"{i}_{day}", HL, body=dict(type="userFillsByTime", user=account,
                  startTime=start, endTime=end, aggregateByTime=False))
    (directory/"depth.json.gz").write_bytes(gzip.compress(encode(evidence), mtime=0))


if __name__ == "__main__":
    main()
