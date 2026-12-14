"""Static check of 008 deliverables. Does not import or rerun the prototype or tests."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
PREFIX = HERE.relative_to(ROOT).as_posix() + "/"
BASE = "1cb516f738e58366b72ac3616353627bf3af50da"
PLAN = "73cbd7f4116eaabfae2dbf0ece7bcb4e2493ca35"
CODE = "0a96a5cfa86a807bb42a224ab24ad7933e483e2f"
RESULT = "134d715f8c2448982325ebab5ee7defd138ab48a"


def check(ok, label):
    if not ok:
        raise SystemExit("FAIL " + label)


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(name):
    return json.loads((HERE / name).read_bytes())


def verify():
    check((HERE / "BASE").read_text().strip() == BASE, "base")
    for previous, rev in ((BASE, PLAN), (PLAN, CODE), (CODE, RESULT)):
        check(git("rev-parse", rev + "^").decode().strip() == previous, "sequence")
        names = git("diff", "--name-only", previous, rev).decode().splitlines()
        for path in names:
            check(path.startswith(PREFIX), "scope " + path)
            check(git("cat-file", "blob", rev + ":" + path) == (ROOT / path).read_bytes(), path)
    git("merge-base", "--is-ancestor", RESULT, "HEAD")
    for line in (HERE / "INPUTS.sha256").read_text().splitlines():
        digest, ref = line.split("  ", 1)
        check(sha(ROOT / ref) == digest, ref)
    print("PASS base, original inputs, scope and pre-test Git history")

    paths = sorted(p for p in HERE.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                   and p != HERE / "SHA256SUMS")
    manifest = [sha(p) + "  " + p.relative_to(HERE).as_posix() for p in paths]
    check(manifest == (HERE / "SHA256SUMS").read_text().splitlines(), "delivery manifest")
    links = 0
    for p in paths:
        check(not p.is_symlink() and p.resolve().is_relative_to(HERE), str(p))
        if p.suffix == ".md":
            for dest in re.findall(r"\]\(([^)#]+)", p.read_text(encoding="utf-8")):
                if dest.startswith("https://"):
                    continue
                actual = (p.parent / dest).resolve()
                check(actual.is_relative_to(ROOT) and actual.is_file(), dest)
                links += 1
        if p.suffix == ".json":
            json.loads(p.read_bytes())
    print(f"PASS {len(paths)} checksums and {links} local file references")

    start, result, tests = (read("run-1/" + f + ".json") for f in ("started", "result", "checks"))
    check(result["commit"] == start["commit"] == CODE and start["attempt"] == 1, "input commit")
    check(result["status"] == "PASS" and result["returncode"] == 0, "return code")
    check(0 < result["child_wall_s"] <= start["max_wall_seconds"] == 45 and
          0 < result["child_cpu_s"] <= start["max_cpu_seconds"] == 30, "budget")
    for name, digest in result["hashes"].items():
        check(sha(HERE / "run-1" / name) == digest, name)
    for k, n in (("source_008", 23), ("regressions", 6)):
        check(tests[k] == dict(errors=0, failures=0, ok=True, skips=0, tests=n), k)
    check(not tests["denied_operations"], "audit events")
    check((HERE / "run-1/output.txt").read_text().count(" ... ok\n") == 29, "test log")
    example = read("run-1/example.json")
    check(example["local_reference"]["audit_only"] and
          example["local_reference"]["available_at"] is None, "secondary quarantine")
    check(len(example["slices"]) == 10 and all(not x["market_eligible"] for x in
          example["slices"] + example["synthetic_audit"] + [example["local_reference"]]), "use")
    check(not read("access.json")["data_attempts"] and read("access.json")["live_status"] == "NOT RUN",
          "live record")
    print("PASS recorded evidence only: 23 + 6, live NOT RUN, no market admission")


if __name__ == "__main__":
    verify()
