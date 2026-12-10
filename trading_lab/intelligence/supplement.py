"""Follow the provider's announced v2 migration without resampling the original cohort."""
import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import archive
from .probe import MARKET, PM, encode, fetch, now, wallet


def main():
    directory = Path(sys.argv[1])
    if datetime.now(timezone.utc).date().isoformat() != "2026-12-10":
        raise SystemExit("Use the dated evidence for offline verification.")
    evidence = {}
    params = dict(condition=MARKET, limit=8, taker_only="false")
    page = fetch(evidence, "market", PM+"/v2/trades", params=params)
    if isinstance(page, dict) and isinstance(page.get("data"), list):
        accounts = list(dict.fromkeys(r["proxy_wallet"].lower() for r in page["data"]
                                      if r.get("condition_id") == MARKET and wallet(r.get("proxy_wallet"))))
        for i, addr in enumerate(accounts[:4]):
            key = dict(condition=MARKET, user=addr)
            fetch(evidence, f"account_{i}_closed", PM+"/v2/positions",
                  params=dict(key, status="CLOSED", sort_by="TIMESTAMP", limit=10))
            fetch(evidence, f"account_{i}_fills", PM+"/v2/trades",
                  params=dict(key, taker_only="false", limit=5))
    historical = archive.audit()
    record = dict(captured_utc=now(), historical=historical, requests=evidence)
    payload = encode(record)
    (directory/"supplement.json").write_bytes(payload)
    print("supplement SHA-256", hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
