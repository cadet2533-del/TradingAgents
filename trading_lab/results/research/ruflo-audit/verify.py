"""Verify this audit offline. Optional checks read pinned Git objects and local npm archives."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
LAB = "cadet2533-del/TradingAgents"
RU = "ruvnet/ruflo"
SHA = {LAB: "7d3ee01be6d78a1155eb2f075fa16312ba34abd3", RU: "9c032d260830b225d9c75e995d664b1a8cdfe625"}
GIT = re.compile(r"https://github.com/(.+?/.+?)/blob/([0-9a-f]{40})/([^#]+)(?:#L(\d+)(?:-L(\d+))?)?$")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(name):
    return json.loads((HERE / name).read_bytes())


def check_files():
    sums = {}
    for line in (HERE / "SHA256SUMS").read_text().splitlines():
        value, name = line.split("  ", 1)
        check(name == Path(name).name and name not in sums, name)
        check(digest((HERE / name).read_bytes()) == value, name)
        sums[name] = value
    expected = {p.name for p in HERE.iterdir() if p.is_file() and p.name != "SHA256SUMS"}
    check(set(sums) == expected, "file inventory")
    print("verified audit files", len(sums))


def inventory(roots):
    references = {r: {} for r in SHA}
    for path in sorted(HERE.glob("*.md")):
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            m = GIT.fullmatch(target)
            if m:
                repo, sha, name, first, last = m.groups()
                check(SHA.get(repo) == sha, target)
                references[repo].setdefault(name, set()).add((int(first or 1), int(last or first or 1)))
            elif not target.startswith("https://"):
                check((HERE / target.split("#")[0]).is_file(), target)
    for name in ("trading_lab/council/roles.json", "trading_lab/PROJECT_LOG.md"):
        references[LAB].setdefault(name, set())
    roles = json.loads((HERE.parents[2] / "council/roles.json").read_bytes())
    for role in roles:
        references[LAB].setdefault(".codex/agents/council_" + role["id"] + ".toml", set())
    for repo, root in roots.items():
        entries = {}
        for name, spans in sorted(references[repo].items()):
            payload = subprocess.check_output(["git", "-C", str(root), "cat-file", "blob", SHA[repo]+":"+name])
            lines = len(payload.splitlines())
            check(all(1 <= a <= b <= lines for a, b in spans), name)
            entries[name] = dict(sha256=digest(payload), bytes=len(payload), lines=lines)
        yield repo, dict(revision=SHA[repo], files=entries)


def archives(folder):
    for p in read("packages.json"):
        path = folder / p["url"].rsplit("/", 1)[1]
        data = path.read_bytes()
        check(len(data) == p["bytes"] and digest(data) == p["sha256"], path)
        sri = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
        check(sri == p["integrity"], path)
        with tarfile.open(path, "r:gz") as archive:
            for name, value in p["selected"].items():
                check(digest(archive.extractfile(name).read()) == value, name)
        print("verified archive", path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ruflo", type=Path, help="Local Git repository containing the pinned Ruflo commit")
    parser.add_argument("--lab", type=Path, help="Local Git repository containing the Lab base")
    parser.add_argument("--archives", type=Path, help="Directory with four tarballs named as in registry URLs")
    args = parser.parse_args()
    check_files()
    expected = read("source-index.json")
    roots = {r: p for r, p in ((LAB, args.lab), (RU, args.ruflo)) if p}
    for r, index in inventory(roots):
        check(index == expected[r], r)
        print("verified pinned Git files", r, len(index["files"]))
    for r, sha in SHA.items():
        check(expected[r]["revision"] == sha, r)
    h = read("history.json")
    check(len(h["commits"]) == 65 and len(h["items"]) == 22, "history")
    runs = read("ci.json")
    extra = read("supplement.json")
    check(len(runs) == 4 and all(r["head_sha"] == SHA[RU] for r in runs + extra["actions"][:1]), "CI")
    check(extra["smoke"]["conclusion"] == "success" and extra["actions"][1]["head_sha"] != SHA[RU], "jobs")
    check(len(read("packages.json")) == 4, "packages")
    if args.archives:
        archives(args.archives)
    print("verified relative links and metadata")


if __name__ == "__main__":
    main()
