"""Reconcile meeting 003 files only. Run from the repository root with PYTHONPATH=."""
from hashlib import sha256
import json
from pathlib import Path

from trading_lab.council.validate import evaluate

HERE = Path(__file__).resolve().parent


def check(ok, label):
    if not ok:
        raise ValueError(label)


def load(name):
    return json.loads((HERE / name).read_bytes())


def verify():
    hashes = {}
    for line in (HERE / "MEETING.sha256").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(name not in hashes and (HERE / name).resolve().is_relative_to(HERE), name)
        check(sha256((HERE / name).read_bytes()).hexdigest() == digest, name)
        hashes[name] = digest

    names, notes = set(), set()
    for q in ["q1", "q2", "q3"]:
        record = load(f"{q}-record.json")
        verdict = evaluate(record)
        check(record["protocol_version"] == 3 and verdict["status"] != "BLOCKED", verdict)
        check(verdict == load(f"{q}-verdict.json") == load(f"{q}-validation.txt"), q)
        proposal = "q3-proposal-v2.txt" if q == "q3" else f"{q}-proposal.txt"
        check(record["proposal"].encode() == (HERE / proposal).read_bytes(), proposal)
        check(record["proposal_sha256"] == hashes[proposal], q)
        packet = load(f"{q}-initial.json")
        for key in ["proposal", "proposal_sha256", "initial", "initial_round_sha256"]:
            check(packet[key] == record[key], (q, key))
        trace = []
        for phase in ["initial", "final"]:
            ballots = []
            for group in range(1, 5):
                fn = f"{q}-{phase}-{group:02}.json"
                batch = load(fn)
                check(batch["question"] == q and batch["proposal_sha256"] == hashes[proposal], fn)
                trace.append(batch["runtime_evidence"])
                ballots.extend(batch["ballots"])
            check(ballots == record[phase], (q, phase))
            for row in ballots:
                name = row["agent_name"]
                check(name not in names and row["evidence"], name)
                names.add(name)
                note = "notes/" + name.split("/")[-1] + ".md"
                if q == "q3" or any("notes/" in e for e in row["evidence"]):
                    check(note in hashes and any(e.endswith(note) for e in row["evidence"]), note)
                    notes.add(note)
        check(trace == record["runtime_evidence"]["batches"], q)
        print(q, verdict["status"], len(trace), "batches,", sum(len(g["events"]) for g in trace), "events")

    check(len(names) == 78 and len(notes) == 35, "unexpected count")
    check(notes == {f for f in hashes if f.startswith("notes/")}, "unmatched notes")
    print(len(names), "unique ballot senders,", len(notes), "notes,", len(hashes), "file hashes verified")


if __name__ == "__main__":
    verify()
