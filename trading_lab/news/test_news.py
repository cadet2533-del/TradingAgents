import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np
from . import chronology
from .archive import digest, canonical, log_dates, timestamp
from .compare import decide, features, paired


class News(unittest.TestCase):
    def test_asof_gaps_and_phase(self):
        d = timestamp("2024-06-05T12:00:00Z")
        onset = d - 1500
        ep = {"utc": "2024-06-05T12:00:00+00:00", "cross_btc": 5, "cross_eth": 7}

        def make(pub, available, tag):
            return dict(
                url="https://coindesk.com/" + tag,
                title=tag,
                qualified=True,
                kind="news",
                source="coindesk.com",
                published=pub,
                seen=available - 60,
                available=available,
            )

        good = [
            make(d - 2700, d - 1800, "a"),
            make(d - 2100, d - 1000, "b"),
            make(d - 300, d + 10, "future"),
        ]
        g = {
            d - j * 900: {"ok": True, "last_modified": d - j * 900}
            for j in (1, 2, 3, 4)
        }
        i = {key: {"ok": True} for key in log_dates(d)}
        with TemporaryDirectory() as td:
            path = Path(td) / "ep"
            path.write_text(json.dumps(ep) + "\n")
            with (
                patch.object(chronology, "EP", path),
                patch.object(chronology, "decisions", return_value=([d], set())),
                patch.object(
                    chronology, "index_archive", return_value=(g, i, good, [], [])
                ),
            ):
                x = chronology.join(None)
                w = x["windows"][0]
                self.assertTrue(w["common"])
                self.assertEqual(w["n_pre_reports"], 1)
                self.assertEqual(w["n_during_reports"], 1)
                self.assertEqual(x["timeline"][1]["phase_at_publication"], "pre")
                self.assertEqual(x["timeline"][1]["phase_when_usable"], "during")
                self.assertEqual(timestamp(w["onset_utc"]), onset)
                del g[d - 900]
                self.assertFalse(chronology.join(None)["windows"][0]["common"])
            with (
                patch.object(chronology, "EP", path),
                patch.object(chronology, "decisions", return_value=([d], set())),
                patch.object(
                    chronology,
                    "index_archive",
                    return_value=(
                        {**g, d - 900: {"ok": True, "last_modified": d - 900}},
                        i,
                        good,
                        [(good[0], "unverified_title_or_publication_time")],
                        [],
                    ),
                ),
            ):
                self.assertFalse(chronology.join(None)["windows"][0]["news_coverage"])

    def test_revision_and_syndication(self):
        first = dict(
            qualified=True,
            available=100,
            url="https://coindesk.com/a",
            title="Bitcoin ETF approved today in the US",
            kind="news",
        )
        late = dict(first, available=150, title="Changed title")
        duplicate = dict(first, available=170, url="https://decrypt.co/b")
        post = dict(
            kind="social",
            available=230,
            url="irc-line",
            qualified=True,
            key="hash",
            links=[digest(canonical(first["url"]).encode())],
        )
        keep, dropped = chronology.first_observations([late, post, duplicate, first])
        self.assertEqual(keep, [first])
        self.assertEqual(len(dropped), 3)

    def test_features_use_only_requested_channels(self):
        r = dict(
            volume_btc=2, volume_eth=3, flow_btc=0.1, flow_eth=0.2, leader="BTC_first"
        )
        w = dict(n_pre_reports=1, s_during_posts=2, future_return=300)
        base = features(w, r, "market")
        self.assertEqual(len(features(w, r, "market_news")), len(base) + 1)
        self.assertEqual(len(features(w, r, "market_news_social")), len(base) + 2)
        self.assertEqual(decide([0.30, 0.46, 0.24]), "sellers")
        self.assertEqual(decide([0.43, 0.2, 0.37]), "mixed")
        out = paired(np.ones(40), np.ones(40), np.arange(40))
        self.assertEqual(out["ci95"], [0.0, 0.0])
        self.assertEqual(out["p"], 1.0)
