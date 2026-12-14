"""Rebuild one isolated issue at a time. Only normalized local rows are inputs."""
from collections import defaultdict
from events import encode, utc_second


def snapshot(records, issue, cutoff):
    """Filter on knowledge first. Diagnostics of future input must not leak either."""
    utc_second(cutoff)
    groups = defaultdict(dict)
    for row in records:
        if (row["mode"] == "synthetic" and not row["audit_only"]
                and row["event_id"] == issue and row["available_at"] <= cutoff):
            # A second receipt of identical evidence must not erase the first one.
            key = encode({k: v for k, v in row.items()
                          if k not in {"first_observed_at", "available_at"}})
            group = groups[row["claim_id"]]
            stamp = (row["available_at"], row["first_observed_at"])
            prior = group.get(key)
            if prior is None or stamp < (prior["available_at"], prior["first_observed_at"]):
                group[key] = row

    excluded = {}
    unique = []
    for key, variants in groups.items():
        if len(variants) != 1:
            excluded[key] = "version_collision"
        else:
            unique.append(next(iter(variants.values())))

    active, past = {}, {}
    copies, changes, originals = {}, {}, {}
    for row in sorted(unique, key=lambda x: (x["available_at"], x["claim_id"])):
        key, parent, copy = row["claim_id"], row["parent"], row["copy_of"]
        if copy:
            src = past.get(copy)
            if (not src or src["available_at"] >= row["available_at"]
                    or row["origin"] is None or row["origin"] != src["origin"]
                    or row["document_sha256"] != src["document_sha256"]):
                excluded[key] = "unproven_copy"
            else:
                copies[key] = copy
            continue
        identity = (row["origin"], row["document_sha256"])
        if row["origin"] is not None and identity in originals:
            copies[key] = originals[identity]
            continue
        if parent:
            src = active.get(parent)
            if (not src or src["source_id"] != row["source_id"]
                    or src["origin"] != row["origin"] or src["event_at"] != row["event_at"]
                    or src["kind"] not in {"fact", "correction"}
                    or src["version"] + 1 != row["version"]
                    or src["available_at"] >= row["available_at"]
                    or src["claimed_published_at"] > row["claimed_published_at"]):
                excluded[key] = "invalid_predecessor"
                continue
            if row["kind"] == "refutation" and src["value"]["gross_cny"] != row["value"]["gross_cny"]:
                excluded[key] = "wrong_target_value"
                continue
            del active[parent]
            changes[parent] = key
        past[key] = active[key] = row
        originals[identity] = key

    facts = [r for r in active.values() if r["kind"] in {"fact", "correction"}]
    refuted = [r for r in active.values() if r["kind"] == "refutation"]
    keys = {(r["event_at"], r["value"]["gross_cny"]) for r in facts}
    denied = {(r["event_at"], r["value"]["gross_cny"]) for r in refuted}
    conflict = len(keys) > 1 or bool(keys & denied)
    if conflict:
        state = "CONFLICT"
    elif facts:
        state = "UNCONFIRMED"
    elif refuted:
        state = "REFUTATION_REPORTED"
    else:
        state = "UNKNOWN"

    # Grouping is descriptive. Even different named origins need corroboration.
    by_origin, by_bytes = defaultdict(list), defaultdict(list)
    for row in facts:
        by_origin[row["origin"] or "UNKNOWN"].append(row["claim_id"])
        by_bytes[row["document_sha256"]].append(row["claim_id"])
    return dict(event_id=issue, as_of=cutoff, state=state,
                active=active, superseded_by=changes, copies=copies, excluded=excluded,
                origins=dict(by_origin), identical_fact_bytes={k: v for k, v in by_bytes.items()
                                                            if len(v) > 1},
                independent_confirmations=None, market_eligible=False)
