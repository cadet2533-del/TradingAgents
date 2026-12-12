"""Regression tests for the publication and cash audit, no network."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from . import audit
from .archive import timestamp
from .supplement import OUT, feed_status, original_post


class ClockChecks(unittest.TestCase):
    def test_decision_and_late_message(self):
        item = {"published": 100, "seen": 3640, "ready": 3700}
        self.assertEqual(audit.matching_episode([3700], item), (3700, "in_time"))
        self.assertEqual(
            audit.matching_episode([3700], dict(item, ready=3701)), (3700, "too_late")
        )
        self.assertEqual(
            audit.matching_episode([3700], dict(item, published=99)), (None, "outside")
        )
        with self.assertRaises(ValueError):
            audit.matching_episode([3700], dict(item, seen=3641))

    def test_no_later_revision_no_reprint(self):
        urls, prints = set(), set()
        item = {
            "article_url": "https://example.org/post?id=1&utm_source=test",
            "title_fingerprint_sha1_v1": "foo",
            "publisher_time_old": False,
            "publisher_time_future": False,
            "clock_drift_overlap": True,
            "title_missing": False,
            "publisher_time_missing": False,
            "observation_time_invalid": False,
            "operational_incident_overlap": None,
            "source_published_at": 1,
            "first_seen_at": 2,
            "fetched_at": 2,
            "signal_ready_at": 3,
        }
        self.assertEqual(feed_status(item, urls, prints), "clock_drift_overlap")
        fixed = dict(
            item,
            clock_drift_overlap=False,
            article_url="https://example.org/post?id=1",
            title_fingerprint_sha1_v1="bar",
        )
        self.assertEqual(feed_status(fixed, urls, prints), "duplicate")
        repost = dict(fixed, article_url="https://example.net/post")
        self.assertEqual(feed_status(repost, urls, prints), "duplicate")
        other = dict(
            fixed,
            article_url="https://example.org/post?id=2",
            title_fingerprint_sha1_v1="unrelated",
        )
        self.assertEqual(feed_status(other, urls, prints), "candidate")
        self.assertEqual(
            feed_status(dict(other, signal_ready_at=0), set(), set()), "clock_order"
        )

    def test_duplicate_social_link(self):
        texts, links = set(), set()

        def status(message):
            return original_post({"content": message}, texts, links)

        self.assertEqual(status("  "), "empty_or_repost")
        self.assertEqual(status("RT @example"), "empty_or_repost")
        self.assertEqual(
            status('New <a href="https://example.org/story">article</a>'), "candidate"
        )
        self.assertEqual(
            status("Story https://example.org/story?utm_medium=forum"),
            "duplicate_text_or_link",
        )


class History(unittest.TestCase):
    def test_frozen_audit(self):
        rows, events, model = audit.inputs()
        with TemporaryDirectory() as tmp:
            audit.frozen(rows, events, model, Path(tmp))
            for name in ("comparison.csv", "changes.csv", "phases.csv"):
                self.assertEqual(
                    (OUT / name).read_bytes(), (Path(tmp) / name).read_bytes()
                )
        v = model["variants"]["market"]
        signals = {
            r["utc"]: r["signal"]
            for r in audit.table(audit.BASE / "predictions.csv")
            if r["variant"] == "market"
        }
        v["base"]["ledger"][0]["legs"][0]["exit"] += 1
        with self.assertRaises(ValueError):
            audit.reconcile(v, rows, signals)

    def test_supplement_never_fills_a_gap_with_zero(self):
        episodes = audit.table(OUT / "episodes.csv")
        self.assertEqual(len(episodes), 1784)
        for r in episodes:
            for channel in ("news", "irc"):
                if r["original_" + channel + "_ok"] != "True":
                    self.assertEqual(r["original_" + channel], "")
            for key in (
                "extra_rss_min",
                "extra_post_candidates_min",
                "technical_merges_min",
            ):
                self.assertTrue(not r[key] or int(r[key]) > 0)
        seen = set()
        records = audit.table(OUT / "timeline.csv")
        by_time = {r["decision_utc"]: r for r in episodes}
        for r in records:
            pub, seen_at, usable, t = [
                timestamp(r[k + "_utc"])
                for k in ("published", "observed", "usable", "decision")
            ]
            self.assertTrue(t - 3600 <= pub <= t and pub <= seen_at <= usable - 60)
            self.assertEqual(usable <= t, r["window_status"] == "in_time")
            self.assertEqual(usable > t, r["phase_when_usable"] == "after_decision")
            ep = by_time[r["decision_utc"]]
            self.assertEqual(r["label"], ep["basket_label"])
            self.assertEqual(r["btc_30m_bp"], ep["btc_30m_bp"])
            self.assertEqual(r["eth_30m_bp"], ep["eth_30m_bp"])
            if r["channel"].startswith("original_"):
                if ep["original_common"] == "True":
                    self.assertEqual(
                        r["use"], "train" if r["decision_utc"] < "2025" else "test"
                    )
                else:
                    self.assertEqual(r["use"], "excluded")
            else:
                self.assertEqual(r["use"], "audit")
            self.assertNotIn((r["channel"], r["ref"], r["url"]), seen)
            seen.add((r["channel"], r["ref"], r["url"]))
        for row in audit.table(OUT / "supplement_coverage.csv"):
            self.assertEqual(row["used_in_models"], "False")
            self.assertEqual(row["verified_complete_hours"], "unknown")
            self.assertEqual(
                int(row["screened"]),
                sum(int(row[k]) for k in ("outside_windows", "too_late", "in_time")),
            )

    def test_feed_and_social_accounting(self):
        feeds = json.loads((OUT / "feeds.json").read_text())
        self.assertEqual(
            sum(sum(row.values()) for row in feeds["statuses"].values()),
            feeds["observations"],
        )
        self.assertEqual(len(feeds["statuses"]), 18)
        social = json.loads((OUT / "social.json").read_text())
        self.assertEqual(sum(social["status"].values()), social["unique_ids"])
        self.assertEqual(
            sum(int(r["first_ids"]) for r in audit.table(OUT / "social_snapshots.csv")),
            social["unique_ids"],
        )

    def test_overlap_is_an_archive_diagnostic_only(self):
        episodes = audit.table(OUT / "episodes.csv")
        rss = [r for r in episodes if r["extra_rss_min"]]
        self.assertEqual(len(rss), 123)
        self.assertFalse(any(r["extra_post_candidates_min"] for r in rss))
        covered = [r for r in rss if r["original_common"] == "True"]
        self.assertEqual(len(covered), 90)
        empty = [r for r in covered if r["original_news"] == "0"]
        self.assertEqual(len(empty), 85)
        found = [
            int(r["rss_original_domains_min"])
            for r in empty
            if r["rss_original_domains_min"]
        ]
        self.assertEqual((len(found), sum(found)), (68, 191))
        sources = audit.table(OUT / "source_matches.csv")
        for r in sources:
            self.assertEqual(
                int(r["records_in_time"]),
                sum(
                    int(r[k])
                    for k in (
                        "pre_to_pre",
                        "pre_to_during",
                        "during_to_during",
                        "no_onset",
                    )
                ),
            )
        self.assertEqual(sum(int(r["matched_urls"]) for r in sources), 7)
