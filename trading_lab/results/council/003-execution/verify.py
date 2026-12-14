"""Read-only integrity check of the published 003 evidence. Does not run any experiment."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
BASE = HERE.relative_to(ROOT).as_posix()
OWNER = "1d86b0357a53a71ef93db43924ce6c4996fdd34e"
REGISTER = "e90562bb8ff14cfa5fe324b1cd7010952b5e1605"
PREFLIGHT = "154806b78df3a536a229e535a90ab7c68e2c35c4"
FREEZE = "25d8c34ed7eacbb2ffae1c095281ade7bf93c749"
RESERVE = "6e111d9facc02874322e99a4a9c2e7b4149d3c32"
RESULT = "e14ce6bc8084054c1d4c415c1bdb59629dd41203"


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT,
                                   env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))


def require(condition, label):
    if not condition:
        raise SystemExit("FAIL: " + label)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(name):
    return json.loads((HERE / name).read_bytes())


def check_files():
    files = sorted(p for p in HERE.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                   and p != HERE / "SHA256SUMS")
    manifest = []
    links = 0
    for p in files:
        require(not p.is_symlink() and p.resolve().is_relative_to(HERE), str(p))
        manifest.append(f"{sha(p)}  {p.relative_to(HERE).as_posix()}")
        if p.suffix == ".json":
            json.loads(p.read_bytes())
        if p.suffix == ".md":
            for ref in re.findall(r"\]\(([^)#]+)", p.read_text(encoding="utf-8")):
                if ref.startswith("https://"):
                    continue
                target = (p.parent / ref).resolve()
                require(target.is_relative_to(ROOT) and target.is_file(), f"{p} -> {ref}")
                links += 1
    require(manifest == (HERE / "SHA256SUMS").read_text().splitlines(), "manifest")
    print(f"PASS manifest ({len(files)} files), JSON and local links ({links} references)")


def check_history():
    chain = [OWNER, REGISTER, PREFLIGHT, FREEZE, RESERVE, RESULT]
    for parent, revision in zip(chain, chain[1:]):
        require(git("rev-parse", revision + "^").decode().strip() == parent, "commit order")
    git("merge-base", "--is-ancestor", RESULT, "HEAD")
    paths = git("diff", "--name-only", OWNER, RESULT).decode().splitlines()
    require(all(p.startswith(BASE + "/") or p == "trading_lab/PROJECT_LOG.md" for p in paths),
            "unexpected historical change")
    steps = [(REGISTER, "q2"), (PREFLIGHT, "q1"), (FREEZE, "q3"),
             (RESERVE, "q3/reservation.json"), (RESULT, "q3/started.json"),
             (RESULT, "q3/outcome.json")]
    verified = set()
    for commit, prefix in steps:
        names = git("ls-tree", "-r", "--name-only", commit, "--", BASE + "/" + prefix)
        require(bool(names), prefix)
        for path in names.decode().splitlines():
            require((ROOT / path).read_bytes() == git("cat-file", "blob", commit + ":" + path),
                    "checkpoint mismatch " + path)
            verified.add(path)
    require(verified == set(paths) - {"trading_lab/PROJECT_LOG.md"}, "checkpoint coverage")
    print(f"PASS Git order and {len(verified)} saved files through {RESULT[:7]}")


def check_admission_records():
    inventory = read("q2/inspection.json")
    docs = inventory["document_hash_match"]
    require(len(docs) == 25 and all(v is True for v in docs.values()), "document hash records")
    dist = inventory["distribution"]
    require(dist["status"] == "PASS" and len(dist["member_sha256_or_target"]) == 61
            and not dist["extra_files"] and not dist["mismatched"], "archive records")
    require(inventory["matches_recorded"] == {"llama.tar.gz": True, "qwen.gguf": True}
            and inventory["external_model_calls"] == inventory["model_executions"] == 0,
            "model inventory")
    two, one = read("q2/admission.json"), read("q1/decision.json")
    require(two["approval"] == one["approval"] == OWNER, "authority")
    require(two["register"] == "PASS" and two["benchmark_admission"] == "BLOCKED"
            and two["benchmark"] == "NOT RUN" and two["observed_scores"] is None
            and two["started_runs"] == two["charged_benchmark_seconds"] == 0, "003.2")
    for path, digest in one["hashes"].items():
        require(sha(ROOT / path) == digest, path)
    scope = one["separate_pilot_blocker"]
    require(scope["cohort"] == 5 and scope["aggregate"] == "PASS"
            and scope["inferred_scale_ceiling"] == "INCONCLUSIVE", "scope blocker")
    require(one["admission"] == "BLOCKED" and one["qualification"] == "NOT RUN" and
            all(one[k] == 0 for k in ("attempts_started", "executor_seconds_charged",
                                      "computed_experiment_seconds", "new_002_http_attempts",
                                      "new_002_reservations", "new_002_runs")), "003.1")
    print("PASS records only: 003.2 and 003.1 BLOCKED, both experiments NOT RUN")


def check_receipt():
    design, lease, start, result, oracle = (read("q3/" + k + ".json") for k in
                                          ("design", "reservation", "started", "outcome", "oracle"))
    require(design["approval"] == OWNER and lease["freeze"] == FREEZE
            and design["proposal_sha256"] == sha(HERE.parent / "003/q3-proposal-v2.txt"),
            "003.3 design")
    require(len(lease["inputs"]) == 8 and all(sha(HERE / "q3" / name) == digest
            for name, digest in lease["inputs"].items()), "frozen inputs")
    require(start["reservation_sha256"] == sha(HERE / "q3/reservation.json"), "receipt")
    require(design["scope"] == lease["scope"] == result["scope"] == oracle["scope"]
            == "OPEN_UNIT_FIXTURES_ONLY", "scope")
    r = result["resources"]
    require(lease["attempt"] == r["attempts"] == design["max_attempts"] == 1
            and lease["attempts_remaining"] == start["attempts_remaining"]
            == r["retries"] == r["remaining_runs"] == 0, "attempt ledger")
    limit = design["max_elapsed_s"]
    require(limit == 900 and lease["deadline_ns"] - lease["start_ns"] == limit * 10**9,
            "deadline")
    t0, t1, t2 = (datetime.fromisoformat(v).timestamp() for v in
                  (lease["start_utc"], start["utc"], r["end_utc"]))
    require(0 < t1-t0 < t2-t0 < limit and t2 < lease["deadline_ns"] / 1e9
            and abs(r["charged_elapsed_s"] - (t2-t0)) < 0.01
            and 0 < r["worker_wall_s"] <= r["charged_elapsed_s"] < limit
            and 0 < r["worker_cpu_s"] <= r["process_cpu_s"] < design["process_cpu_cap_s"],
            "recorded time")
    require(result["status"] == "PASS" and len(result["tests"]) == 18
            and all(v is True for v in result["tests"].values()), "status")
    for field in ("counts", "passing", "passing_families", "critical_ids", "kappa"):
        require(result["observed"][field] == oracle[field], "reported " + field)
    require(result["invalid_inputs_rejected"] == oracle["rejections"]
            and result["objections"] == oracle["objection_sets"], "reported negative cases")
    require(len(result["design_calculations"]["scenarios"]) == 9, "planning table")
    print("PASS 003.3 evidence only: 18 recorded checks, 1 attempt, 0 remaining")


if __name__ == "__main__":
    check_files()
    check_history()
    check_admission_records()
    check_receipt()
