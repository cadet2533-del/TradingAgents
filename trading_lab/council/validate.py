"""Fail-closed structural validator for council records; not runtime attestation."""
import argparse
import hashlib
import json
import re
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

def evaluate_v2(record):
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

def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_batch(batch, phase, position, roles, rows, used_names):
    label = f"{phase}: batch {position}"
    require(batch["phase"] == phase and batch["batch"] == position, f"{label}: out of order")
    events = batch["events"]
    count = len(roles)
    require(isinstance(events, list) and len(events) == 2 * count + 2, f"{label}: incomplete event trace")
    names = {}
    for role, event in zip(roles, events[:count]):
        name = event["agent_name"]
        require(event["event"] == "spawn_agent" and event["role"] == role
                and event["fork_turns"] == "none", f"{label}: invalid spawn")
        require(isinstance(name, str) and re.fullmatch(r"/root/[a-z0-9_]+", name)
                and name not in used_names, f"{label}: invalid or reused canonical name")
        used_names.add(name)
        names[name] = role
    for event, state in ((events[count], "running"), (events[-1], "completed")):
        require(event["event"] == "list_agents"
                and event["statuses"] == {name: state for name in names}, f"{label}: missing {state} snapshot")
    delivered = set()
    for event in events[count+1:-1]:
        name = event["sender"]
        require(event["event"] == "FINAL_ANSWER" and name in names and name not in delivered,
                f"{label}: invalid final sender")
        row = rows[names[name]]
        ballot = json.loads(event["payload"])
        public_ballot = {k: v for k, v in row.items() if k not in ("agent_name", "batch")}
        require(row["agent_name"] == name and ballot == public_ballot, f"{label}: ballot differs from delivery")
        delivered.add(name)


def evaluate_v3(record):
    proposal = record["proposal"]
    require(isinstance(proposal, str) and proposal.strip(), "missing proposal")
    digest = hashlib.sha256(proposal.encode("utf-8")).hexdigest()
    require(record["proposal_sha256"] == digest, "proposal hash mismatch")
    runtime = record["runtime_evidence"]
    require(runtime["interface"] == "managed_collaboration", "unknown runtime interface")
    trace = runtime["batches"]
    require(isinstance(trace, list) and len(trace) == 2 * len(BATCHES), "need eight runtime batches")
    names = set()
    initial_digest = None
    for turn, phase in enumerate(("initial", "final")):
        ballots = record[phase]
        require(isinstance(ballots, list) and len(ballots) == len(ROLES), f"{phase}: need exactly 13 ballots")
        rows = {}
        for ballot in ballots:
            role = ballot["role"]
            require(role in ROLES and role not in rows, f"{phase}: unknown or duplicate role")
            require(ballot["proposal_sha256"] == digest, f"{phase}: wrong proposal hash")
            require(ballot["vote"] in ("YES", "NO", "ABSTAIN"), f"{phase}: invalid vote")
            require(isinstance(ballot["rationale"], str) and ballot["rationale"].strip(),
                    f"{phase}: missing rationale")
            for key in ("evidence", "objections"):
                require(isinstance(ballot[key], list)
                        and all(isinstance(item, str) and item.strip() for item in ballot[key]),
                        f"{phase}: invalid {key}")
            require(ballot["vote"] != "YES" or not ballot["objections"],
                    f"{phase}: YES with unresolved objections")
            keys = {"role", "agent_name", "batch", "proposal_sha256", "vote", "rationale", "evidence", "objections"}
            if phase == "final":
                keys.add("initial_round_sha256")
                require(ballot.get("initial_round_sha256") == initial_digest,
                        "final ballot refers to different initial packet")
            require(set(ballot) == keys, f"{phase}: unexpected ballot fields")
            rows[role] = ballot
        for position, roles in enumerate(BATCHES, 1):
            require(all(type(rows[r]["batch"]) is int and rows[r]["batch"] == position for r in roles),
                    f"{phase}: wrong batch for role")
            verify_batch(trace[turn * len(BATCHES) + position - 1], phase, position, roles, rows, names)
        if phase == "initial":
            initial_digest = ballot_digest(ballots)
            require(record.get("initial_round_sha256") == initial_digest, "initial packet hash mismatch")
    dissent = {r: rows[r]["vote"] for r in sorted(ROLES) if rows[r]["vote"] != "YES"}
    return {"status": "OWNER_REVIEW" if dissent else "UNANIMOUS_RECORDED", "dissent": dissent,
            "note": "Recorded event consistency only; compare with the original session transcript."}


def evaluate(record):
    try:
        version = record.get("protocol_version")
        if version == 2:
            return evaluate_v2(record)
        require(version == 3, "batch protocol version 2 or 3 required")
        return evaluate_v3(record)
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
