"""Fail-closed structural validator for council records; not runtime attestation."""
import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path

ROLES = {r["id"] for r in json.loads(Path(__file__).with_name("roles.json").read_text(encoding="utf-8"))}

BATCHES = json.loads(Path(__file__).with_name("batches.json").read_text(encoding="utf-8"))
assert [len(batch) for batch in BATCHES] == [4, 3, 3, 3]
assert len({r for batch in BATCHES for r in batch}) == sum(map(len, BATCHES)) == len(ROLES)
assert {r for batch in BATCHES for r in batch} == ROLES

def ballot_digest(rows):
    ordered = sorted(rows, key=lambda row: row["role"])
    payload = json.dumps(ordered, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return dt

def evaluate(record):
    try:
        proposal = record["proposal"]
        if not isinstance(proposal, str) or not proposal.strip():
            raise ValueError("missing proposal")
        digest = hashlib.sha256(proposal.encode("utf-8")).hexdigest()
        if record["proposal_sha256"] != digest:
            raise ValueError("proposal hash mismatch")
        if not isinstance(record["runtime_evidence"], str) or not record["runtime_evidence"].strip():
            raise ValueError("missing runtime trace reference")
        if record.get("protocol_version") != 2:
            raise ValueError("batch protocol version 2 required")
        round_maps = []
        initial_digest = None
        all_threads = set()
        for phase in ("initial", "final"):
            rows = record[phase]
            if not isinstance(rows, list) or len(rows) != len(ROLES):
                raise ValueError(f"{phase}: need exactly 13 ballots")
            by_role = {}
            threads = set()
            starts, ends = [], []
            for row in rows:
                role, thread = row["role"], row["thread_id"]
                if role not in ROLES or role in by_role:
                    raise ValueError(f"{phase}: unknown or duplicate role")
                if not isinstance(thread, str) or not thread.strip() or thread in all_threads:
                    raise ValueError(f"{phase}: missing or duplicate thread")
                if row["proposal_sha256"] != digest or row["vote"] not in ("YES", "NO", "ABSTAIN"):
                    raise ValueError(f"{phase}: invalid proposal or vote")
                if not isinstance(row["rationale"], str) or not row["rationale"].strip():
                    raise ValueError(f"{phase}: missing rationale")
                for key in ("evidence", "objections"):
                    if not isinstance(row[key], list) or not all(isinstance(x, str) and x.strip() for x in row[key]):
                        raise ValueError(f"{phase}: invalid {key}")
                if row["vote"] == "YES" and row["objections"]:
                    raise ValueError(f"{phase}: YES with unresolved objections")
                start, end = timestamp(row["started_at"]), timestamp(row["finished_at"])
                if start >= end:
                    raise ValueError(f"{phase}: invalid time interval")
                expected_batch = next(i for i, batch in enumerate(BATCHES, 1) if role in batch)
                if type(row.get("batch")) is not int or row["batch"] != expected_batch:
                    raise ValueError(f"{phase}: wrong batch for {role}")
                if phase == "final" and row.get("initial_round_sha256") != initial_digest:
                    raise ValueError("final ballot refers to different initial packet")
                if phase == "initial" and "initial_round_sha256" in row:
                    raise ValueError("initial ballot must not reference initial packet")
                starts.append(start)
                ends.append(end)
                threads.add(thread)
                all_threads.add(thread)
                by_role[role] = row
            previous_end = None
            for i, batch in enumerate(BATCHES, 1):
                begin = [timestamp(by_role[r]["started_at"]) for r in batch]
                finish = [timestamp(by_role[r]["finished_at"]) for r in batch]
                if max(begin) >= min(finish):
                    raise ValueError(f"{phase}: batch {i} has no common activity interval")
                if previous_end is not None and min(begin) < previous_end:
                    raise ValueError(f"{phase}: batch {i} began before preceding batch finished")
                previous_end = max(finish)
            if phase == "initial":
                initial_digest = ballot_digest(rows)
            round_maps.append((by_role, max(ends), min(starts)))
        initial, initial_end, _ = round_maps[0]
        final, _, final_start = round_maps[1]
        if final_start < initial_end:
            raise ValueError("final round began before initial round completed")
        dissent = {r:final[r]["vote"] for r in sorted(ROLES) if final[r]["vote"] != "YES"}
        return {"status": "OWNER_REVIEW" if dissent else "UNANIMOUS_RECORDED", "dissent": dissent,
                "note": "Structural validation only; runtime evidence must be verified separately."}
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        return {"status": "BLOCKED", "reason": str(error)}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    try:
        result = evaluate(json.loads(args.record.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        result = {"status": "BLOCKED", "reason": str(error)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "UNANIMOUS_RECORDED" else 2

if __name__ == "__main__":
    raise SystemExit(main())
