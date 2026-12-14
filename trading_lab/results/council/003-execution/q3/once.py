"""Single-use open fixture check only. No model, council, network or pilot access."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import signal
import sys
import time

BASE = Path(__file__).resolve().parent
RESERVATION = BASE / "reservation.json"
TICKET = Path("/tmp/003-open-check-20261214.ticket")
INPUTS = ["design.json", "oracle.json", "open_cases.csv", "markers.csv", "scorer.py",
          "open_check.py", "once.py", "protocol.md"]
APPROVAL = "1d86b0357a53a71ef93db43924ce6c4996fdd34e"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def exclusive(path, obj):
    with path.open("x", encoding="utf-8") as file:
        json.dump(obj, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())


def frozen():
    config = json.loads((BASE / "design.json").read_bytes())
    proposal = BASE.parents[1] / "003/q3-proposal-v2.txt"
    if (config["scope"] != "OPEN_UNIT_FIXTURES_ONLY" or config["max_attempts"] != 1
            or config["max_elapsed_s"] != 900 or config["approval"] != APPROVAL
            or platform.python_version() != config["python"]
            or sha(proposal.read_bytes()) != config["proposal_sha256"]):
        raise SystemExit("BLOCKED: input, approval or runtime mismatch")
    return config, {k: sha((BASE / k).read_bytes()) for k in INPUTS}


def reserve(freeze):
    if any((BASE / f).exists() for f in ("reservation.json", "started.json", "outcome.json")):
        raise SystemExit("BLOCKED: already reserved")
    config, inputs = frozen()
    if len(freeze) != 40 or any(c not in "0123456789abcdef" for c in freeze):
        raise SystemExit("BLOCKED: full freeze commit required")
    ticket = os.urandom(32)
    with TICKET.open("xb") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(ticket)
    wall_ns = time.time_ns()
    mono_ns = time.monotonic_ns()
    exclusive(RESERVATION, dict(scope=config["scope"], freeze=freeze, inputs=inputs,
                               attempt=1, attempts_remaining=0, start_utc=utc(),
                               start_ns=wall_ns, monotonic_ns=mono_ns,
                               deadline_ns=wall_ns+900_000_000_000,
                               ticket_commitment=sha(ticket)))


def execute():
    lease = json.loads(RESERVATION.read_bytes())
    config, inputs = frozen()
    if (lease["inputs"] != inputs or lease["attempt"] != 1 or lease["attempts_remaining"] != 0
            or not TICKET.is_file() or sha(TICKET.read_bytes()) != lease["ticket_commitment"]):
        raise SystemExit("BLOCKED: absent ticket or changed inputs")

    def elapsed():
        wall = (time.time_ns()-lease["start_ns"])/1e9
        mono = (time.monotonic_ns()-lease["monotonic_ns"])/1e9
        if min(wall, mono) < 0 or abs(wall-mono) > 2:
            raise RuntimeError("timer discontinuity")
        return max(wall, mono)

    remaining = config["max_elapsed_s"]-elapsed()
    if remaining < 5 or (BASE / "outcome.json").exists():
        raise SystemExit("BLOCKED: closed")
    exclusive(BASE / "started.json", dict(utc=utc(), reservation_sha256=sha(RESERVATION.read_bytes()),
                                          remaining_at_start_s=remaining, attempts_remaining=0))
    # Irreversibly consume only our own ephemeral, non-credential ticket.
    with TICKET.open("r+b") as ticket:
        ticket.truncate(0)
        os.fsync(ticket.fileno())
    cap = min(config["process_cpu_cap_s"], int(remaining)-2)
    resource.setrlimit(resource.RLIMIT_CPU, (cap, cap+1))
    memory = config["process_memory_mib"] * 1024**2
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    signal.setitimer(signal.ITIMER_REAL, remaining-1)
    start, cpu = time.monotonic(), time.process_time()
    try:
        # The input directory is first, after verification of all source bytes.
        sys.path.insert(0, str(BASE))
        from open_check import run
        outcome = run(config)
    except Exception as exc:
        outcome = dict(status="FAIL", exception=type(exc).__name__)
    outcome["resources"] = dict(end_utc=utc(), charged_elapsed_s=elapsed(),
                                worker_wall_s=time.monotonic()-start,
                                worker_cpu_s=time.process_time()-cpu,
                                process_cpu_s=time.process_time(),
                                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                                tokens=None, quota_debit=None, manual_seconds=None, extra_rub=0,
                                attempts=1, retries=0, remaining_runs=0)
    if outcome["resources"]["charged_elapsed_s"] >= config["max_elapsed_s"]:
        outcome["status"] = "BLOCKED"
    exclusive(BASE / "outcome.json", outcome)
    print(outcome["status"])
    if outcome["status"] != "PASS":
        raise SystemExit(2)


if __name__ == "__main__":
    if sys.argv[1:2] == ["reserve"] and len(sys.argv) == 3:
        reserve(sys.argv[2])
    elif sys.argv[1:] == ["execute"]:
        execute()
    else:
        raise SystemExit("No default action. This authorization permits one check in total.")
