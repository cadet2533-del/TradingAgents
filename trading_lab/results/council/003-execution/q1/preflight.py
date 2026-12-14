"""003.1 documentary eligibility only. No imports from the pilot or network clients."""
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import time
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
REV = "1d86b0357a53a71ef93db43924ce6c4996fdd34e"
C = "trading_lab/results/council/"
P = "trading_lab/results/intelligence/pilot002/actions/"


def blob(name):
    return subprocess.check_output(["git", "show", REV + ":" + name])


def require(ok, label):
    if not ok:
        raise ValueError(label)


def now():
    return datetime.now(timezone.utc).isoformat()


def preflight():
    start, clock, cpu = now(), time.monotonic(), time.process_time()
    checked = {}
    for line in blob(P+"SHA256SUMS").decode().splitlines():
        sha, file = line.split("  ", 1)
        checked[file] = hashlib.sha256(blob(file)).hexdigest()
        require(sha == checked[file], file)
    prior = json.loads(blob(P+"admission.json"))
    require(prior["pilot_started"] is False and prior["reserved_live_execution_consumed"] is False,
            "historical reservation state changed")
    old = json.loads(blob(C + "003-acceptance/facts.json"))["pilot"]
    require(hashlib.sha256(blob(C+"002-revised-proposal.md")).hexdigest() == old["document_hash"],
            "scope changed")
    review = [r for r in old["tests"] if r["cohort"] == 5 and not r["halt"]]
    require(len(review) == 1 and review[0]["aggregate"] == "PASS"
            and review[0]["inferred_scale_ceiling"] == "INCONCLUSIVE", "review mismatch")
    paths = ["journal.py", "runner.py", "quality.py", "plan.py"]
    pilot = ["trading_lab/intelligence/pilot002/"+file for file in paths]
    for path in pilot:
        require(blob(path) == Path(path).read_bytes(), path)
        checked[path] = hashlib.sha256(blob(path)).hexdigest()
    docs = json.loads((HERE.parent / "q2/github.json").read_bytes())
    repo = json.loads((HERE.parent / "q2/visibility.json").read_bytes())
    public_compute = (repo["fields"]["public"] == "true" and all(
        docs[k]["http"] == "200" for k in ("billing", "hardware", "terms", "vm")))
    # Findings for this fixed documentary snapshot, not an automated legal determination.
    requirements = {
        "standard_public_job_compute_only": "PASS" if public_compute else "BLOCKED",
        "full_chain_zero_cost": "BLOCKED",
        "lawful_source_and_expiry_evidence": "BLOCKED",
        "vm_loss_durable_state_and_external_latest_version": "BLOCKED",
        "partial_report_survives_vm_loss": "BLOCKED",
        "independent_expiry_of_all_copies": "BLOCKED",
    }
    missing = [k for k, v in requirements.items() if v != "PASS"]
    require(bool(missing), "new facts would require manual re-evaluation")
    return dict(assignment="003.1", approval=REV, candidate=prior["executor"],
                documentary_checks=requirements, historical_only=prior["conditions"],
                hashes=checked, admission="BLOCKED", qualification="NOT RUN",
                separate_pilot_blocker=review[0], attempts_started=0,
                max_runs=1, executor_minutes_limit=90, computation_minutes_limit=15,
                executor_seconds_charged=0, computed_experiment_seconds=0,
                new_002_http_attempts=0, new_002_reservations=0, new_002_runs=0,
                extra_rub=0, token_and_quota_debit=None, manual_seconds=None,
                script_only=dict(start=start, finish=now(), wall_s=time.monotonic()-clock,
                                 cpu_self_s=time.process_time()-cpu,
                                 peak_self_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                                 children_cpu_s=sum(resource.getrusage(resource.RUSAGE_CHILDREN)[:2])))


if __name__ == "__main__":
    print(json.dumps(preflight(), indent=2))
