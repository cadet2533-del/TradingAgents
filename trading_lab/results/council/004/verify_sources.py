"""Offline cross-check. Read cached upstream data as bytes only, without invoking their programs."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from inventory import inventory

HERE = Path(__file__).resolve().parent


def check(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def verify(cache):
    summary = {}
    docs = {}
    for path in sorted((HERE / "sources").glob("*.json")):
        data = read(path)
        key = path.stem
        if key == "unavailable":
            check(all(v["curl_status"] != 0 and v["sha256"] is None for v in data.values()), key)
            summary["blocked_doc_urls"] = len(data)
        elif "revision" in data:
            project = data["repository"].removeprefix("https://github.com/")
            paths = [f["path"] for f in data["files"]]
            expected = data["revision"]
            rebuilt = inventory(cache, project, expected, paths)
            issues = rebuilt.pop("issues_first_page", None)
            old = data.pop("issues_first_page")
            # Mutable tags/issues are checked only against the original cache.
            tags = rebuilt.pop("recent_merged_tags")
            old_tags = data.pop("recent_merged_tags")
            check(rebuilt == data, key)
            if issues:
                for k in ("open_sample", "sha256", "url"):
                    check(issues[k] == old[k], k)
            desc = subprocess.check_output(["git", "--git-dir", str(cache / (key+".git")),
                                            "describe", "--tags", "--always", expected], text=True)
            summary[key] = dict(files=len(paths), reachable=data["reachable_commits"],
                                issues_matched=len(old["open_sample"]) if issues else None,
                                tags_match=(tags == old_tags), describe=desc.strip())
        else:
            for name, item in data.items():
                check(name not in docs and item["response"].startswith("200 "), name)
                check(item["revision"] in item["url"] and
                      sha(cache / (name+".page")) == item["sha256"], name)
                docs[name] = item["url"]
    for script, args in [("recount", [cache/"bench.md"]),
                         ("hooks", [cache/"ponytail.git", cache/"codex-schema.page"])]:
        check(subprocess.check_output([sys.executable, str(HERE / (script+".py")), *map(str,args)])
              == (HERE / (script+".json")).read_bytes(), script)
    episodes = HERE.parents[1] / "news/audit/episodes.csv"
    with episodes.open(encoding="utf-8", newline="") as file:
        all_rows = list(csv.DictReader(file))
    common = [r for r in all_rows if r["original_common"] == "True"]
    overlap = [r for r in common if r["extra_rss_min"]]
    zeros = [r for r in overlap if r["original_news"] == "0"]
    observed = [r for r in zeros if int(r["rss_original_domains_min"] or 0) > 0]
    counts = list(map(len,(all_rows,common,overlap,zeros,observed)))
    check(counts == [1784,1198,90,85,68], counts)
    return dict(repositories_and_gaps=summary, pinned_documents=len(docs),
                ponytail_recount_match=True, hook_sets_match=True,
                news_table_sha256=sha(episodes), news_nested_counts=counts)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cache", type=Path)
    print(json.dumps(verify(cli.parse_args().cache), indent=2))
