"""Join archive coverage and only information observable by each decision."""

import json
from bisect import bisect_left, bisect_right
from collections import deque
from difflib import SequenceMatcher
import re

from .archive import (
    ROOT,
    EP,
    NEG,
    POS,
    canonical,
    decisions,
    digest,
    log_dates,
    timestamp,
    utc,
)


def first_observations(items):
    seen_urls = {}
    recent = deque()
    social_text = {}
    link_seen = {}
    kept = []
    excluded = []
    for r in sorted(items, key=lambda v: (v["available"], v["url"])):
        t = r["available"]
        why = None
        if not r["qualified"]:
            seen_urls[r["url"]] = t
            excluded.append((r, "unverified_title_or_publication_time"))
            continue
        if r["kind"] == "social":
            if social_text.get(r["key"], -(10**15)) >= t - 172800:
                why = "repeated_social_text"
            if any(link_seen.get(k, -(10**15)) >= t - 172800 for k in r["links"]):
                why = "shared_link_repost"
            social_text[r["key"]] = t
            for k in r["links"]:
                link_seen[k] = t
        else:
            if r["url"] in seen_urls:
                why = "repeated_source_url"
            norm = " ".join(
                re.findall(r"[\w]+", re.split(r"\s[|–—]\s", r["title"].casefold())[0])
            )
            tokens = set(norm.split())
            while recent and recent[0][0] < t - 172800:
                recent.popleft()
            if not why and len(tokens) >= 3:
                for _, prev, pt in recent:
                    if norm == prev or (
                        len(tokens & pt) / max(1, len(tokens | pt)) >= 0.65
                        and SequenceMatcher(None, norm, prev, autojunk=False).ratio()
                        >= 0.88
                    ):
                        why = "headline_reprint"
                        break
            if not why:
                recent.append((t, norm, tokens))
            link_seen[digest(canonical(r["url"]).encode())] = t
            seen_urls[r["url"]] = t
        if why:
            excluded.append((r, why))
        else:
            kept.append(r)
    return kept, excluded


def index_archive(folder):
    gkg = {}
    irc = {}
    items = {}
    files = sorted(folder.glob("*.json"))
    if [p.stem for p in files] != [f"{i:02}" for i in range(12)]:
        raise ValueError("Incomplete saved news archive shards")
    for p in files:
        batch = json.loads(p.read_text())
        gkg.update((r["t"], r) for r in batch["gkg"])
        irc.update((r["date"], r) for r in batch["irc"])
        for r in batch["items"]:
            key = (r["url"], r["available"])
            if key in items and r != items[key]:
                # No precedence can be established for disagreeing copies at the same timestamp.
                r = dict(r, qualified=False)
            items[key] = r
    fed = json.loads((ROOT / "g1_cycle/sources.json").read_text())
    releases = []
    for f in fed["fed_pages"]:
        if "official_release_utc" not in f:
            continue
        t = timestamp(f["official_release_utc"])
        r = dict(
            kind="official",
            source="federalreserve.gov/FOMC",
            url=canonical(f["url"]),
            published=t,
            seen=t,
            available=t + 60,
            title="FOMC statement " + utc(t)[:10],
            positive=False,
            negative=False,
            qualified=True,
        )
        items[(r["url"], r["available"])] = r
        releases.append(r)
    good, bad = first_observations(items.values())
    return gkg, irc, good, bad, releases


def join(folder):
    gkg, irc, good, bad, fed = index_archive(folder)
    gt = [r["available"] for r in good]
    unknown = sorted(
        [r for r, why in bad if why == "unverified_title_or_publication_time"],
        key=lambda x: x["available"],
    )
    ut = [r["available"] for r in unknown]
    episodes = {
        timestamp(e["utc"]): e for e in map(json.loads, EP.read_text().splitlines())
    }
    times, controls = decisions()
    windows = []
    timeline = []
    controls_news = {r["url"]: r for r in fed}
    exposures = {}
    social_keys = ("posts", "positive", "negative")
    news_keys = ("reports", "official", "positive", "negative")
    for t in times:
        ep = episodes.get(t)
        cross = (
            [v for v in (ep["cross_btc"], ep["cross_eth"]) if v is not None]
            if ep
            else []
        )
        onset = t - 1800 + 60 * min(cross) if cross else None
        shards = [gkg.get(t - j * 900, {}) for j in (1, 2, 3, 4)]
        daylogs = [irc.get(d, {}) for d in log_dates(t)]
        cg = all(x.get("ok") and x["last_modified"] + 60 <= t for x in shards)
        cs = all(x.get("ok") for x in daylogs)
        suspects = unknown[bisect_left(ut, t - 3600) : bisect_right(ut, t)]
        nu = len(suspects)
        # An undatable item cannot be silently counted as no news.
        valid_news = cg and nu == 0
        common = bool(ep and onset is not None and valid_news and cs)
        feats = {
            f"{channel}_{phase}_{k}": 0
            for channel, keys in [("n", news_keys), ("s", social_keys)]
            for phase in ("pre", "during")
            for k in keys
        }
        n = s = 0
        for r in good[bisect_left(gt, t - 3600) : bisect_right(gt, t)]:
            if not (t - 3600 <= r["published"] <= t):
                continue
            ph = (
                "pre"
                if onset and r["available"] < onset
                else "during"
                if onset
                else "unclassified"
            )
            pph = (
                "pre"
                if onset and r["published"] < onset
                else "during"
                if onset
                else "unclassified"
            )
            social = r["kind"] == "social"
            ch = "s" if social else "n"
            s += int(social)
            n += int(not social)
            if ph != "unclassified":
                pref = f"{ch}_{ph}_"
                feats[pref + ("posts" if social else "reports")] += 1
                if not social:
                    feats[pref + "official"] += int(r["kind"] == "official")
                for name, rx in [("positive", POS), ("negative", NEG)]:
                    feats[pref + name] += (
                        int(r[name]) if social else len(rx.findall(r["title"]))
                    )
            timeline.append(
                dict(
                    decision_utc=utc(t),
                    window="episode" if ep else "calendar",
                    common=common,
                    onset_utc=utc(onset) if onset else "",
                    published_utc=utc(r["published"]),
                    first_seen_utc=utc(r["seen"]),
                    usable_utc=utc(r["available"]),
                    phase_at_publication=pph,
                    phase_when_usable=ph,
                    source=r["source"],
                    kind=r["kind"],
                    url=r["url"],
                    title=r.get("title", ""),
                    first_message_hash=r.get("key", ""),
                )
            )
            if t in controls and not social and valid_news:
                controls_news[r["url"]] = r
        w = dict(
            decision_utc=utc(t),
            type="episode" if ep else "calendar",
            calendar=t in controls,
            onset_utc=utc(onset) if onset else "",
            gkg_files_ok=cg,
            undatable_observations=nu,
            news_coverage=valid_news,
            social_coverage=cs,
            common=common,
            news_observed=n,
            social_observed=s,
            **{
                k: v if (valid_news if k.startswith("n_") else cs) and onset else None
                for k, v in feats.items()
            },
        )
        windows.append(w)
        if ep:
            exposures[t] = (w, ep)
    return dict(
        windows=windows,
        timeline=timeline,
        exposures=exposures,
        calendar_news=list(controls_news.values()),
        bad_sources=[
            dict(
                url=r["url"],
                source=r["source"],
                observed_utc=utc(r["available"]),
                reason=why,
            )
            for r, why in bad
        ],
        gkg=gkg,
        irc=irc,
        good=good,
    )
