"""Offline cross-checks only. No imports from the collector or network calls."""
import json
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
BASE = "62c1304220e0649e0c7328081928371060d7d968"
TRANSPORT = "c6f5fd49ffc77524450323d00f80ffbe7ea02289"
RIGHTS = "33263d0e083732a2117c3a27410d81c143a194d5"
PARSERS = "bb6830b099e30cdbc48a53099dc39cb7eeb6854a"
DATA = "20f4c1076df4687972cf313506ebbbf30479ea34"
KEYS = ("robots", "terms", "guide", "rss", "release")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=HERE)


def load(name):
    return json.loads((HERE / (name + ".json")).read_text())


def dt(s):
    t = datetime.fromisoformat(s)
    check(t.utcoffset() == timedelta(0), "expected UTC")
    return t


def main():
    plan = git("show", BASE + ":./../PLAN.md").decode()
    for before, after in zip((BASE, TRANSPORT, RIGHTS, PARSERS), (TRANSPORT, RIGHTS, PARSERS, DATA)):
        check(git("rev-parse", after + "^").decode().strip() == before, "history")
    files = git("ls-tree", "--name-only", DATA, "--", ".").decode().splitlines()
    for name in files:
        check(git("show", DATA + ":./" + name) == (HERE / name).read_bytes(), name)
    check({f.name for f in HERE.glob("*.reserved.json")} == {k + ".reserved.json" for k in KEYS},
          "reservation set")
    policy = load("admission-03")["policy"]
    check(policy["observations_current"] and policy["state"] == "enforced"
          and policy["mode"] == "restricted" and policy["additional_hosts"] ==
          policy["ecb_effective"] == ["www.ecb.europa.eu"], "scope")
    rows = {k: load(k) for k in KEYS}
    check(all(rows["robots"]["fields"]["can_fetch"].values())
          and rows["guide"]["fields"]["press_feed_link"], "documentary evidence")
    urls = {row["url"] for row in rows.values()}
    check(len(urls) == 5 and all(u.startswith("https://www.ecb.europa.eu/") and u in plan
                                 for u in urls), "URL list")
    previous = None
    gaps, drift, http_timing = [], [], []
    for key, row in rows.items():
        check(load(key + ".reserved") == {k: row[k] for k in ("key", "url", "method", "reserved_utc")},
              key + " reservation")
        check(row["key"] == key and row["method"] == "GET" and row["status"] == 200 and
              row["complete"] and row["result"] == row["parsing"] == "OK", key + " status")
        reserved, start, headers, end, done = [dt(row[k + "_utc"]) for k in
                                               ("reserved", "start", "headers", "end", "finished")]
        check(reserved <= start <= headers <= end <= done, key + " chronology")
        if previous:
            gap = (start - previous).total_seconds()
            check(gap >= rows["robots"]["fields"]["crawl_delay"] == 5, "delay")
            gaps.append(gap)
        previous = end
        check(0 < row["bytes_read"] <= 2**21 and re.fullmatch("[0-9a-f]{64}", row["sha256_read"]),
              key + " digest format / length")
        check(0 < row["duration_ns"] <= 20_000_000_000 and (done-reserved).total_seconds() <= 30
              and row["process_cpu_ns"] <= 5_000_000_000 and row["peak_rss_kib"] <= 256 * 1024,
              key + " limits")
        drift.append(abs(round((end-start).total_seconds()*1e9) - row["duration_ns"]))
        stamp = parsedate_to_datetime(row["date"])
        http_timing.append(stamp <= headers and stamp + timedelta(seconds=1) > start)
    rss = rows["rss"]["fields"]
    check(rows["rss"]["content_type"] == "application/rss+xml" and rss["rss_version"] == "2.0"
          and rss["channel_link_ecb"] and rss["channel_has_title"], "RSS")
    check(all(rss[k] == rss["item_count"] > 0 for k in (
        "titles_present", "links_present", "ecb_https_links", "distinct_links",
        "pubdates_present", "valid_pubdates", "distinct_instants")), "counts")
    check(sum(rss["pubdate_suffixes"].values()) == rss["item_count"] and rss["nonincreasing_valid_times"]
          and not rss["future_vs_parse"] and not rss["missing_or_unresolved"], "dates")
    latest = dt(rss["latest_utc"])
    check(dt(rss["earliest_utc"]) <= latest <= dt(rows["rss"]["end_utc"]), "range")
    article, facts = rows["release"], load("release-facts")
    tags = article["fields"]
    check(article["content_type"].startswith("text/html") and tags["canonical_matches"]
          and tags["evidence"]["attribution_notice"] and all(tags["near_refinancing"].values()), "HTML")
    check(facts["url"] == article["url"] and facts["url_id"] == tags["url_id"]
          and facts["received_utc"] == article["end_utc"] and facts["sha256_read"] == article["sha256_read"]
          and tags["iso_date_attributes"]["article:published_time"] == [facts["published_day"]]
          and tags["evidence"]["printed_date"] and facts["published_instant_utc"] is None
          and not facts["market_eligible"], "fact linkage")
    print("Offline ledger checks OK. No replay or re-hash of discarded bodies.")
    print("Files matching data commit:", len(files))
    print("GET records: 3 documentation + 2 targets. Inter-request gaps (s):", gaps)
    print("Max absolute wall/monotonic duration difference (ns):", max(drift))
    print("HTTP Date second overlaps request through headers:", sum(http_timing), "/", len(rows))
    print("Body bytes / target bytes:", sum(r["bytes_read"] for r in rows.values()),
          sum(rows[k]["bytes_read"] for k in KEYS[-2:]))
    print("Sum recorded CPU ns / max peak RSS KiB:", sum(r["process_cpu_ns"] for r in rows.values()),
          max(r["peak_rss_kib"] for r in rows.values()))
    print("Latest pubDate minus lastBuildDate (s):", (latest - dt(rss["channel_build_utc"])).total_seconds())
    print("RSS body completion minus latest pubDate:", dt(rows["rss"]["end_utc"]) - latest)


if __name__ == "__main__":
    main()
