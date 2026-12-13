"""Audit the Git objects of meeting 003 with the standard library only. Run at repo root."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

REV = "a15509f99e98b459280645385f61255808aeef19"
REVIEW = "eb72bb964f88d95a80155cf8bca28922e3f34d3c"
BASE = "trading_lab/results/council/003/"
CONFIG = "trading_lab/council/"
GROUPS = [["chair", "finance", "quant", "intelligence"],
          ["redteam", "microstructure", "behavior"], ["news", "architect", "critic"],
          ["risk", "data", "economist"]]


def check(test, what):
    if not test:
        raise ValueError(what)


def git(*args):
    return subprocess.check_output(["git", *args])


def unique(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate JSON key")
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def ancestors(a, b):
    check(a != b, "identical checkpoints")
    git("merge-base", "--is-ancestor", a, b)


def packet_hash(rows):
    canonical = json.dumps(sorted(rows, key=lambda x: x["role"]), ensure_ascii=False,
                           separators=(",", ":"), sort_keys=True)
    return digest(canonical.encode())


def manifest(files, name):
    seen = {}
    for entry in files[name].decode().splitlines():
        target, path = entry.split("  ", 1)
        check(path not in seen and path in files and path != name, entry)
        seen[path] = digest(files[path])
        check(seen[path] == target, path)
    return seen


def cache_check(directory, key, payload, note):
    # Only compare the exact expected agent filenames, never treat cache as a transcript.
    info = {}
    for ext, raw in [("json", payload.encode()), ("md", note)]:
        path = directory / (key + "." + ext)
        if raw is not None and path.is_file() and not path.is_symlink():
            blob = path.read_bytes()
            info[ext] = {"sha256": digest(blob), "match": blob == raw or (
                ext == "json" and blob == raw + b"\n")}
    return info


def audit(cache=None):
    ancestors(REV, REVIEW)
    check(not git("diff", "--name-only", REV, REVIEW, "--", BASE), "review changed packet")
    for path in [CONFIG + p for p in ("validate.py", "test_validate.py", "batches.json",
                                       "roles.json", "README.md")] + ["trading_lab/PROJECT_GATES.md"]:
        check(git("show", "7fd0e80:" + path) == git("show", REV + ":" + path)
              == Path(path).read_bytes(), path)
    check(decode(git("show", REV + ":" + CONFIG + "batches.json")) == GROUPS, "batch config")
    check([x["id"] for x in decode(git("show", REV + ":" + CONFIG + "roles.json"))]
          == sum(GROUPS, []), "role config")
    names = git("ls-tree", "-r", "--name-only", REV, BASE).decode().splitlines()
    files = {f[len(BASE):]: git("show", REV + ":" + f) for f in names}
    for path in names:
        check(Path(path).read_bytes() == files[path[len(BASE):]], path)
    sums = manifest(files, "MEETING.sha256")
    check(len(sums) == 94 and set(sums) == set(files) - {"MEETING.sha256"}, "inventory")
    manifests = {p: len(manifest(files, p)) for p in files if p.endswith(".sha256")}
    result = {"snapshot": REV, "review": REVIEW, "manifest_sha256": digest(files["MEETING.sha256"]),
              "verified": sums, "manifests": manifests, "decisions": {}}
    senders, notes, deliveries = set(), set(), {}
    last = None
    events = Counter()

    def checkpoint(name):
        commit = git("log", "-1", "--diff-filter=A", "--format=%H", REV, "--", BASE + name).decode().strip()
        check(git("show", commit + ":" + BASE + name) == files[name], "changed " + name)
        return commit

    for q in ["q1", "q2", "q3"]:
        filename = q + ("-proposal-v2.txt" if q == "q3" else "-proposal.txt")
        proposal = files[filename]
        freeze = checkpoint(filename)
        expected = digest(proposal)
        record = decode(files[q + "-record.json"])
        packet = decode(files[q + "-initial.json"])
        frozen_at = checkpoint(q + "-initial.json")
        check(record["protocol_version"] == 3 and record["proposal"].encode() == proposal
              and record["proposal_sha256"] == expected, "text " + q)
        check(packet == {k: record[k] for k in ("proposal", "proposal_sha256", "initial",
                                               "initial_round_sha256")}, "packet " + q)
        initial = packet_hash(packet["initial"])
        check(initial == record["initial_round_sha256"], "digest " + q)
        trace = record["runtime_evidence"]
        check(trace["interface"] == "managed_collaboration" and len(trace["batches"]) == 8, q)
        summary = result["decisions"][q] = dict(freeze=freeze, proposal=expected, initial=initial,
                                               packet_commit=frozen_at, groups=[])
        for turn, phase in enumerate(["initial", "final"]):
            rows = []
            for n, roles in enumerate(GROUPS, 1):
                file = f"{q}-{phase}-{n:02}.json"
                commit = checkpoint(file)
                if last:
                    ancestors(last, commit)
                last = commit
                ancestors(freeze, commit)
                if turn:
                    ancestors(frozen_at, commit)
                elif n == 4:
                    check(frozen_at == commit, "packet not at checkpoint")
                group = decode(files[file])
                check(group["question"] == q and group["proposal_sha256"] == expected, file)
                batch = group["runtime_evidence"]
                check(batch == trace["batches"][4 * turn + n - 1]
                      and batch["batch"] == n and batch["phase"] == phase, file)
                ballots, log = group["ballots"], batch["events"]
                size = len(roles)
                check([x["role"] for x in ballots] == roles, file)
                ids = [x["agent_name"] for x in ballots]
                check(len(set(ids)) == size and not senders.intersection(ids), ids)
                senders.update(ids)
                check(len(log) == 2 * size + 2, file)
                events.update(x["event"] for x in log)
                for j, role in enumerate(roles):
                    check(log[j] == dict(event="spawn_agent", role=role, agent_name=ids[j],
                                         fork_turns="none"), file)
                for index, state in [(size, "running"), (-1, "completed")]:
                    check(log[index] == dict(event="list_agents", statuses=dict.fromkeys(ids, state)), file)
                messages = log[size + 1:-1]
                check(sorted(m["sender"] for m in messages) == sorted(ids), file)
                audit_rows = []
                for msg in messages:
                    check(msg["event"] == "FINAL_ANSWER", file)
                    name = msg["sender"]
                    key = name.split("/")[-1]
                    check(name == "/root/" + key and re.fullmatch(r"[a-z0-9_]+", key), name)
                    b = ballots[ids.index(name)]
                    payload = msg["payload"]
                    fields = {"role", "proposal_sha256", "vote", "evidence", "rationale", "objections"}
                    if turn:
                        fields.add("initial_round_sha256")
                        check(b["initial_round_sha256"] == initial, name)
                    body = decode(payload)
                    check(set(body) == fields and dict(body, batch=n, agent_name=name) == b, name)
                    check(b["proposal_sha256"] == expected and b["vote"] == "YES"
                          and b["objections"] == [] and b["rationale"].strip() and b["evidence"]
                          and all(s.strip() for s in b["evidence"]), name)
                    deliveries[key] = payload
                    note = "notes/" + key + ".md"
                    linked = any(note in s for s in b["evidence"])
                    check(linked == (note in files), note)
                    if linked:
                        check(note not in notes and files[note].decode().strip()
                              and checkpoint(note) == commit, note)
                        notes.add(note)
                    item = dict(sender=name, role=b["role"], payload_sha256=digest(payload.encode()),
                                attachment=note if linked else None, evidence_links=len(b["evidence"]))
                    if cache:
                        item["local_copies"] = cache_check(cache, key, payload, files.get(note))
                    audit_rows.append(item)
                summary["groups"].append(dict(file=file, commit=commit, events=len(log),
                                              responses=audit_rows))
                rows.extend(ballots)
            check(rows == record[phase] and len(rows) == 13, phase)
            summary[phase + "_votes"] = dict(Counter(b["vote"] for b in rows))
        verdict = decode(files[q + "-verdict.json"])
        check(verdict["status"] == "UNANIMOUS_RECORDED" and verdict["dissent"] == {}
              and verdict == decode(files[q + "-validation.txt"]), q)
    check(len(senders) == 78 and len(notes) == 35
          and notes == {p for p in files if p.startswith("notes/")}, "notes")
    check(events == Counter(spawn_agent=78, list_agents=48, FINAL_ANSWER=78), "event counts")
    restored = {}
    for key in ["c33_arch", "i32_red", "i32_beh", "i32_micro"]:
        memo = files["q2-final-03-resume.md" if key == "c33_arch" else "q3-initial-02-resume.md"].decode()
        pair = [digest((deliveries[key] + "\n").encode()), sums["notes/" + key + ".md"]]
        check(all(s in memo for s in pair), key)
        restored[key] = pair
    previous = files["q2-final-01-interrupted.md"].decode()
    names = re.findall(r"/root/\w+", previous)
    check(len(set(names)) == 4 and set(names) == {
        b["agent_name"] for b in decode(files["q2-final-01.json"])["ballots"]}, "recovery")
    check(result["decisions"]["q2"]["initial"] in previous, "recovery digest")
    check(not senders.intersection({"/root/f32_" + s for s in ["beh", "micro", "red"]}), "excluded")
    result.update(unique_names=len(senders), attached_notes=len(notes), events=dict(events),
                  redelivery_digests=restored, interrupted_q2=names)
    return result


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]) if len(sys.argv) > 1 else None), indent=2))
