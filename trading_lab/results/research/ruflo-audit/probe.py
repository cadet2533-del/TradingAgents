"""Offline probes for reviewed, hash-pinned pure functions. No npm, package imports or network."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2]
HIVE = "package/dist/src/mcp-tools/hive-mind-tools.js"
DUAL = "package/node_modules/@claude-flow/codex/dist/dual-mode/orchestrator.js"
CLI = next(p for p in json.loads((HERE / "packages.json").read_text()) if p["name"] == "@claude-flow/cli")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def inputs(path):
    if path.is_dir():
        raw = {name: (path / ("npm-cli--" + name.replace("/", "_"))).read_bytes()
               for name in (HIVE, DUAL)}
    else:
        require(hashlib.sha256(path.read_bytes()).hexdigest() == CLI["sha256"], "archive digest")
        with tarfile.open(path, "r:gz") as archive:
            raw = {name: archive.extractfile(name).read() for name in (HIVE, DUAL)}
    for name, data in raw.items():
        require(hashlib.sha256(data).hexdigest() == CLI["selected"][name], name)
    return {name: data.decode().splitlines() for name, data in raw.items()}


def run(path):
    sources = inputs(path)
    groups = json.loads((LAB / "council/batches.json").read_text())
    # Only the two vote functions and two scheduling methods reviewed in this revision.
    body = "\n".join(sources[HIVE][19:43] + sources[HIVE][67:88])
    methods = "\n".join(sources[DUAL][295:371])
    code = ('"use strict"; const path = require("node:path");\n' + body +
            "\nclass Schedule {\n" + methods + "\n}\nconst groups = " + json.dumps(groups) + ";\n" +
            (HERE / "cases.cjs").read_text())
    node = shutil.which("node")
    require(node, "Node.js 24 required")
    result = subprocess.run([node, "--permission", "--input-type=commonjs", "-"], input=code,
                            capture_output=True, env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
                            text=True, timeout=5, check=True)
    observed = json.loads(result.stdout)
    baseline = json.loads((LAB / "results/council/002-first-meeting-v3.json").read_text())
    validator = runpy.run_path(str(LAB / "council/validate.py"))
    evaluate = validator["evaluate"]
    observed["lab"] = {"saved_002": evaluate(baseline)["status"],
                       "yes_count": sum(row["vote"] == "YES" for row in baseline["final"])}
    for key, what in [("other_runtime", "interface"), ("missing_batch", "batches")]:
        runtime = dict(baseline["runtime_evidence"])
        runtime[what] = "ruflo" if what == "interface" else runtime[what][:-1]
        observed["lab"][key] = evaluate(dict(baseline, runtime_evidence=runtime))["status"]
    require(observed["lab"] == {"saved_002": "OWNER_REVIEW", "yes_count": 1,
                                "other_runtime": "BLOCKED", "missing_batch": "BLOCKED"}, "v3")
    return observed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Local CLI 3.88.0 tarball or saved audit cache")
    print(json.dumps(run(parser.parse_args().archive), indent=2, sort_keys=True))
