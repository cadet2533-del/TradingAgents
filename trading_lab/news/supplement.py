"""Audit supplementary observations. Never import prices, model fitting or trading code."""

import argparse
import csv
import html
import io
import itertools
import json
import math
import re
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import urlopen

from .archive import ROOT, canonical, digest, timestamp, utc

RSS = "Dymyt-ry/btc-news-forward-price-reactions"
RSS_SHA = "8d9e79eb199f6586873410ed7b0e69e866d91be0"
SOCIAL = "stiles/trump-truth-social-archive"
SOCIAL_SHA = "40a883423715efc76c2f7f157cd9485e73708168"
EXCHANGE = "binance/binance-spot-api-docs"
EXCHANGE_SHA = "bbc11e79619c2f8e864e20f03222d67992ebcce2"
START, END = map(timestamp, ("2023-01-01T00:00:00Z", "2026-12-01T00:00:00Z"))
OUT = ROOT / "news/audit"
ARCHIVES = {
    "news_index": "e1167bfe82b9f7b1fa8f5b7fb838173ff58a1e1370815a7ffa0735846c93480a",
    "source_registry": "8ad1f7172abb88e045a1e6baeda0ad8046aa10ac1a78000beb6c819e99041313",
    "source_health": "186d625af3e921ddc7eb5c50e69a6825f4d6c5ef6010938d5f502f7a423b9beb",
    "clock_drift_windows": "a2010b8930c5364caf60f72ef259eadba232820eab54a81694b91b07dedb89f3",
}


def save(folder, name, rows):
    with (folder / (name + ".csv")).open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def git(repo, *args):
    return subprocess.check_output(["git", "--git-dir", str(repo), *args])


def history(repo, rev, path):
    lines = git(
        repo, "log", "--first-parent", "--reverse", "--format=%H %ct", rev, "--", path
    )
    return [
        (s, int(t)) for s, t in (line.split() for line in lines.decode().splitlines())
    ]


def original_post(row, seen_text, seen_links):
    text = html.unescape(row["content"] or "")
    links = set(re.findall(r'href=["\x27](https?://[^"\x27]+)', text, re.IGNORECASE))
    plain = " ".join(re.sub("<[^>]+>", " ", text).casefold().split())
    links.update(re.findall(r"https?://[^\s]+", plain))
    if not plain or re.match(r"^(?:rt|retruth|reposted|reblog)\b", plain):
        return "empty_or_repost"
    # Treat a repeated link conservatively even if the commentary changed.
    keys = {canonical(link) for link in links}
    key = digest(plain.encode())
    repeat = key in seen_text or bool(keys & seen_links)
    seen_text.add(key)
    seen_links.update(keys)
    return "duplicate_text_or_link" if repeat else "candidate"


def social(repo, folder):
    name = "data/truth_archive.csv"
    snapshots = [
        (sha, t)
        for sha, t in history(repo, SOCIAL_SHA, name)
        if t < timestamp("2025-10-27T00:00:00Z")
    ]
    if not all(a[1] < b[1] for a, b in itertools.pairwise(snapshots)):
        raise ValueError("CSV snapshot clocks not increasing")
    ids, texts, links = set(), set(), set()
    counts = Counter()
    dates, items = [], []
    for i, (sha, t) in enumerate(snapshots):
        body = git(repo, "cat-file", "blob", f"{sha}:{name}")
        f = io.TextIOWrapper(io.BytesIO(body), encoding="utf-8-sig", newline="")
        new = []
        for r in csv.DictReader(f):
            uid = r["id"]
            if uid in ids:
                continue
            ids.add(uid)
            created = datetime.fromisoformat(r["created_at"])
            if created.utcoffset() is None:
                raise ValueError("Missing timezone")
            new.append((math.ceil(created.timestamp()), uid, r))
        dates.append(
            {
                "commit_utc": utc(t),
                "commit": sha,
                "first_ids": len(new),
                "gap_s": t - snapshots[i - 1][1] if i else None,
            }
        )
        for pub, uid, r in sorted(new):
            if not (
                uid.isdigit()
                and r["url"] == "https://truthsocial.com/@realDonaldTrump/" + uid
            ):
                counts["unverified_url"] += 1
                continue
            if pub > t:
                counts["clock_order"] += 1
                continue
            reason = original_post(r, texts, links)
            if i == 0:
                reason = "initial_backfill"
            elif t + 60 - pub > 3600:
                reason = "over_hour_old"
            counts[reason] += 1
            if reason == "candidate":
                items.append(
                    {
                        "channel": "social_snapshot",
                        "source": "Truth Social",
                        "published": pub,
                        "seen": t,
                        "ready": t + 60,
                        "url": r["url"],
                        "ref": sha,
                    }
                )
    save(folder, "social_snapshots", dates)
    return items, {
        "repository": SOCIAL,
        "version": SOCIAL_SHA,
        "changed_csvs": len(dates),
        "first": dates[0]["commit_utc"],
        "last": dates[-1]["commit_utc"],
        "max_change_gap_seconds": max(d["gap_s"] or 0 for d in dates),
        "unique_ids": len(ids),
        "status": counts,
    }


def fetch(path, url):
    if not path.exists():
        with urlopen(url, timeout=40) as r:
            b = r.read(16_000_001)
        if len(b) > 16_000_000:
            raise ValueError("Oversized source")
        path.write_bytes(b)
    return path.read_bytes()


def exchange(repo, cache, folder):
    changes = [
        (s, t)
        for s, t in history(repo, EXCHANGE_SHA, "CHANGELOG.md")
        if START <= t < END
    ]
    pulls = {}
    pages = []
    for n in range(1, 7):
        url = f"https://api.github.com/repos/{EXCHANGE}/pulls?state=closed&sort=created&direction=desc&per_page=100&page={n}"
        b = fetch(cache / f"pulls{n}.json", url)
        data = json.loads(b)
        pages.append({"url": url, "sha256": digest(b), "count": len(data)})
        for pr in data:
            if (
                pr["merged_at"]
                and pr["base"]["ref"] == "master"
                and pr["base"]["repo"]["full_name"] == EXCHANGE
            ):
                pulls[pr["merge_commit_sha"]] = pr
        if len(data) < 100:
            break
    rows, items = [], []
    for sha, t in changes:
        pr = pulls.get(sha)
        url = f"https://github.com/{EXCHANGE}/commit/{sha}"
        rows.append(
            {
                "commit_utc": utc(t),
                "commit_url": url,
                "merged_utc": pr["merged_at"] if pr else None,
                "pr_url": pr["html_url"] if pr else None,
            }
        )
        if pr:
            public = timestamp(pr["merged_at"])
            items.append(
                {
                    "channel": "technical_merge",
                    "source": "Binance Spot API",
                    "published": public,
                    "seen": public,
                    "ready": public + 60,
                    "url": pr["html_url"],
                    "ref": sha,
                }
            )
    save(folder, "exchange", rows)
    return items, {
        "repository": EXCHANGE,
        "version": EXCHANGE_SHA,
        "changes": len(rows),
        "confirmed_merges": len(items),
        "start": rows[0]["commit_utc"],
        "end": rows[-1]["commit_utc"],
        "pages": pages,
    }


def feed_status(r, seen_urls, fingerprints):
    url = r["article_url"]
    fp = r["title_fingerprint_sha1_v1"]
    if (
        not url
        or urlsplit(url).scheme not in {"https", "http"}
        or not urlsplit(url).hostname
    ):
        return "missing_url"
    # Preserve query IDs. Remove tracking parameters only.
    query = [
        (k, v)
        for k, v in parse_qsl(urlsplit(url).query)
        if not k.startswith(("utm_", "fbclid", "gclid"))
    ]
    key = canonical(url) + ("?" + urlencode(sorted(query)) if query else "")
    dup = key in seen_urls or (fp and fp in fingerprints)
    seen_urls.add(key)
    if fp:
        fingerprints.add(fp)
    if dup:
        return "duplicate"
    if not fp:
        return "missing_fingerprint"
    for flag in (
        "title_missing",
        "publisher_time_missing",
        "publisher_time_future",
        "publisher_time_old",
        "observation_time_invalid",
        "clock_drift_overlap",
        "operational_incident_overlap",
    ):
        if r[flag]:
            return flag
    times = [
        r[k]
        for k in (
            "source_published_at",
            "first_seen_at",
            "fetched_at",
            "signal_ready_at",
        )
    ]
    if None in times or times != sorted(times):
        return "clock_order"
    return "candidate"


def feeds(cache, folder):
    import pyarrow.parquet as pq

    def load(name):
        p = cache / f"{name}.parquet"
        b = fetch(
            p,
            f"https://raw.githubusercontent.com/{RSS}/{RSS_SHA}/data/{name}/unknown.parquet",
        )
        if digest(b) != ARCHIVES[name]:
            raise ValueError(name)
        return pq.read_table(p).to_pylist()

    health = load("source_health")
    drift = load("clock_drift_windows")
    save(folder, "feed_days", health)
    save(folder, "clock_drift", drift)
    rows = load("news_index")
    sources = load("source_registry")
    statuses = {r["source_name"]: Counter() for r in sources}
    urls, prints, items = set(), set(), []
    for r in sorted(rows, key=lambda x: (x["first_seen_at"], x["event_id"])):
        status = feed_status(r, urls, prints)
        source = r["source_name"]
        statuses[source][status] += 1
        if status != "candidate":
            continue
        pub, seen, done = [
            math.ceil(r[k].timestamp())
            for k in ("source_published_at", "first_seen_at", "signal_ready_at")
        ]
        items.append(
            {
                "channel": "rss",
                "source": source,
                "published": pub,
                "seen": seen,
                "ready": done + 60,
                "url": r["article_url"],
                "ref": r["event_id"],
            }
        )
    save(
        folder,
        "regulators",
        [
            {
                "source": r["source"],
                "published_utc": utc(r["published"]),
                "first_seen_utc": utc(r["seen"]),
                "usable_utc": utc(r["ready"]),
                "url": r["url"],
                "event_id": r["ref"],
            }
            for r in items
            if r["source"] in {"SEC", "FED"}
        ],
    )
    table = []
    for s in sources:
        name = s["source_name"]
        days = [d for d in health if d["source_name"] == name]
        table.append(
            {
                "source": name,
                "feed": s["feed_url"],
                "first": s["first_seen_at"].isoformat(),
                "last": s["last_seen_at"].isoformat(),
                "observations": s["row_count"],
                "eligible_clocks_and_unique": statuses[name]["candidate"],
                "logged_days": len(days),
                "days_with_failures": sum(d["failures"] > 0 for d in days),
                "days_without_checks": sum(d["logged_checks"] == 0 for d in days),
            }
        )
    save(folder, "feeds", table)
    return items, {
        "repository": RSS,
        "version": RSS_SHA,
        "sha256": ARCHIVES,
        "observations": len(rows),
        "statuses": statuses,
        "drift_windows": len(drift),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cache", type=Path)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("source", choices=["social", "exchange", "feeds"])
    args = ap.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.source == "social":
        observations, meta = social(args.cache / "social.git", args.out)
    elif args.source == "exchange":
        observations, meta = exchange(args.cache / "exchange.git", args.cache, args.out)
    else:
        observations, meta = feeds(args.cache, args.out)
    (args.out / (args.source + ".json")).write_text(json.dumps(meta, indent=2) + "\n")
    (args.cache / (args.source + ".json")).write_text(json.dumps(observations))
    print(args.source, len(observations))
