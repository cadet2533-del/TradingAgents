"""Bounded local acceptance batch, separate from the offline adapters."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import sysconfig
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
REGRESSIONS = ("trading_lab.news.test_news.News", "trading_lab.news.test_audit.ClockChecks")


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def save(path, data):
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def worker(folder):
    import unittest
    from importlib.metadata import version

    denied = []

    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
            denied.append(event)
            raise PermissionError("offline tests only")
        if event == "open" and isinstance(args[0], str):
            path = os.path.abspath(args[0])
            if ("/trading_lab/runs/" in path or
                    ("/trading_lab/results/" in path and "/results/research/" not in path)):
                denied.append("outside research results")
                raise PermissionError("historical data forbidden")

    sys.addaudithook(offline)
    sys.path[:0] = [str(HERE), str(ROOT)]
    from example import build

    result = build()
    save(folder / "example.json", result)
    suites = (("source_008", ("test_008",)), ("regressions", REGRESSIONS))
    summary = {}
    total = 0
    for name, targets in suites:
        suite = unittest.defaultTestLoader.loadTestsFromNames(targets)
        total += suite.countTestCases()
        if total > 64:
            raise RuntimeError("batch test limit")
        run = unittest.TextTestRunner(verbosity=2).run(suite)
        summary[name] = dict(tests=run.testsRun, errors=len(run.errors),
                             failures=len(run.failures), skips=len(run.skipped),
                             ok=run.wasSuccessful() and not run.skipped and run.testsRun > 0)
    summary["denied_operations"] = denied
    summary["packages_for_regressions"] = {p: version(p) for p in ("scikit-learn", "numpy", "pandas")}
    save(folder / "checks.json", summary)
    if denied or not all(summary[k]["ok"] for k, _ in suites) or summary["regressions"]["tests"] != 6:
        raise SystemExit(1)


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def record():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    if git("status", "--porcelain"):
        raise SystemExit("Require clean input commit")
    commit = git("rev-parse", "HEAD")
    git("merge-base", "--is-ancestor", (HERE / "BASE").read_text().strip(), commit)
    for line in (HERE / "INPUTS.sha256").read_text().splitlines():
        expected, path = line.split("  ", 1)
        if digest(ROOT / path) != expected:
            raise SystemExit("Changed input " + path)
    for n in range(1, 4):
        folder = HERE / f"run-{n}"
        if not folder.exists():
            break
        if not (folder / "result.json").exists():
            raise SystemExit("Unfinished attempt. No automatic retry")
        prior = json.loads((folder / "result.json").read_bytes())
        if prior["status"] != "FAIL" or prior["commit"] == commit:
            raise SystemExit("No further batch for this result or commit")
    else:
        raise SystemExit("All batches consumed")
    files = [Path("/usr/share/zoneinfo") / name for name in
             ("tzdata.zi", "Asia/Tokyo", "Asia/Shanghai", "Europe/Berlin", "UTC")]
    files.append(Path(sysconfig.get_path("stdlib")) / "zoneinfo/_zoneinfo.py")
    params = dict(attempt=n, commit=commit, start_utc=now(), python=platform.python_version(),
                  host_arch=platform.machine(), tzdata=files[0].read_text().splitlines()[0],
                  dependency_hashes={str(p.relative_to(p.parents[1])): digest(p) for p in files},
                  max_wall_seconds=45, max_cpu_seconds=30, max_as_mib=1536, max_tests=64)
    folder.mkdir()
    save(folder / "started.json", params)
    env = dict(PATH=os.defpath, LANG="C.UTF-8", TZ="UTC", OPENBLAS_NUM_THREADS="1",
               OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", BLIS_NUM_THREADS="1",
               NUMEXPR_NUM_THREADS="1")
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic()
    status, rc = "BLOCKED", None
    with (folder / "output.txt").open("xb") as log:
        try:
            proc = subprocess.run([sys.executable, "-I", "-B", str(HERE / "check.py"),
                                   "--child", str(folder)], cwd=ROOT, env=env, preexec_fn=limits,
                                  timeout=45, stdout=log, stderr=subprocess.STDOUT)
            rc = proc.returncode
            status = "PASS" if rc == 0 else ("FAIL" if rc > 0 else "BLOCKED")
        except subprocess.TimeoutExpired:
            log.write(b"TIMEOUT\n")
    elapsed = time.monotonic() - start
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = usage.ru_utime + usage.ru_stime - before.ru_utime - before.ru_stime
    if elapsed > 45 or cpu > 30:
        status = "BLOCKED"
    receipt = dict(commit=commit, status=status, end_utc=now(), returncode=rc,
                   child_wall_s=elapsed, child_cpu_s=cpu, children_peak_rss_kib=usage.ru_maxrss,
                   charges_rub=0, tokens=None, quota_debit=None, manual_seconds=None,
                   hashes={p.name: digest(p) for p in folder.iterdir() if p.is_file()})
    save(folder / "result.json", receipt)
    print(json.dumps(receipt, sort_keys=True))
    if status != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    if sys.argv[1:] == ["--record"]:
        record()
    elif len(sys.argv) == 3 and sys.argv[1] == "--child":
        target = Path(sys.argv[2])
        if (target.parent != HERE or not (target / "started.json").is_file()
                or (target / "result.json").exists()
                or resource.getrlimit(resource.RLIMIT_CPU)[0] != 30):
            raise SystemExit("Use the bounded parent process")
        worker(target)
    else:
        raise SystemExit("No default run")
