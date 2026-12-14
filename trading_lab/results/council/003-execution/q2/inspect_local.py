"""Read-only inventory of evidence for 003.2. No model import, subprocess or networking."""
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import resource
import shutil
import sys
import sysconfig
import tarfile
import time

HERE = Path(__file__).resolve().parent
COUNCIL = HERE.parents[1]
LAB = COUNCIL.parents[1]
LOCAL = LAB / "runs/local-model"
CACHE = Path(sys.argv[1]) if len(sys.argv) > 1 else None
GH = Path(sys.argv[2]) if len(sys.argv) > 2 else None


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def describe(path):
    if not path.is_file():
        return None
    return dict(bytes=path.stat().st_size, sha256=sha(path))


def archive(artifact, expected):
    if not artifact.is_file() or sha(artifact) != expected:
        return {"status": "BLOCKED"}
    entries, bad = {}, []
    with tarfile.open(artifact, "r:gz") as tar:
        for obj in tar:
            name = Path(obj.name)
            if name.is_absolute() or ".." in name.parts or name.parts[0] != "llama-b13120":
                raise ValueError("unapproved member path")
            if obj.isdir():
                continue
            if obj.name in entries:
                raise ValueError("duplicate archive member")
            local = LOCAL / name
            if obj.isreg() and not local.is_symlink() and local.is_file():
                with tar.extractfile(obj) as stream:
                    value = file_digest(stream, "sha256").hexdigest()
                valid = value == sha(local)
            elif obj.issym() and local.is_symlink():
                value = obj.linkname
                valid = os.readlink(local) == value and local.resolve().is_relative_to(
                    (LOCAL / "llama-b13120").resolve())
            else:
                value, valid = None, False
            entries[obj.name] = value
            if not valid:
                bad.append(obj.name)
    extras = sorted(str(f.relative_to(LOCAL)) for f in (LOCAL / "llama-b13120").rglob("*")
                    if not f.is_dir() and str(f.relative_to(LOCAL)) not in entries)
    return dict(status="FAIL" if bad or extras else "PASS", mismatched=bad,
                extra_files=extras, member_sha256_or_target=entries)


def inspect():
    start, wall, cpu = now(), time.monotonic(), time.process_time()
    sources = read(COUNCIL / "003-acceptance/sources.json")
    sources.update(read(COUNCIL / "004/sources/providers.json"))
    alt = read(COUNCIL / "004/sources/alternatives.json")
    for name in ("codex", "codex-lic"):
        sources[name] = alt[name]
    documents = {}
    for short, data in sources.items():
        path = CACHE / (short + ".page") if CACHE else None
        documents[short] = sha(path) == data["sha256"] if path and path.is_file() else None
    for short, data in read(HERE / "github.json").items():
        path = GH / (short + ".md") if GH else None
        documents["github/" + short] = (sha(path) == data["sha256"]
                                          if path and path.is_file() else None)
    if False in documents.values():
        raise ValueError("source changed")
    prior = read(COUNCIL / "003-acceptance/facts.json")["model"]
    actual = {f: describe(LOCAL / f) for f in ("qwen.gguf", "llama.tar.gz")}
    details = archive(LOCAL / "llama.tar.gz", prior["llama.tar.gz"]["sha256"])
    matches = {f: actual[f] == prior[f] for f in actual}
    rights = LOCAL / "llama-b13120/LICENSE"
    provenance = {}
    if documents["mirror-list"]:
        weights = read(CACHE / "mirror-list.page")["qwen"]
        provenance["mirror"] = weights
        provenance["qwen_matches_mirror"] = all(
            (actual["qwen.gguf"] or {}).get(k) == weights[k] for k in ("bytes", "sha256"))
    if documents["llama-assets"]:
        text = (CACHE / "llama-assets.page").read_text()
        name = "llama-b13120-bin-ubuntu-x64.tar.gz"
        left = text.index(name)
        provenance["runtime_digest_in_release_entry"] = (
            prior["llama.tar.gz"]["sha256"] in text[left:text.index("</li>", left)])
    provenance["local_license_matches_b13120"] = (
        rights.is_file() and sha(rights) == sources["llama-rights"]["sha256"])
    cg = Path("/sys/fs/cgroup")
    hardware = {name: (cg/name).read_text().strip() if (cg/name).is_file() else None
                for name in ("cpu.max", "memory.max", "memory.current")}
    hardware.update(architecture=platform.machine(), disk_free_bytes=shutil.disk_usage(LAB).free,
                    nvidia_control_device_present=Path("/dev/nvidiactl").exists())
    runtime = {"python": sys.version.split()[0], "python_sha256": sha(Path(sys.executable)),
               "license": describe(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt")}
    result = dict(utc_start=start, hardware=hardware, runtime=runtime, artifact_hashes=actual,
                  matches_recorded=matches, distribution=details, provenance=provenance,
                  document_hash_match=documents, model_executions=0,
                  external_model_calls=0, measured_scope="this read-only script only")
    result.update(wall_seconds=time.monotonic()-wall, cpu_seconds=time.process_time()-cpu,
                  max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  utc_end=now())
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    inspect()
