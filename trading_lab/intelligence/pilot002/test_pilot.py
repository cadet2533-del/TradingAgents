"""Controlled-transport tests. No network and no historical account data."""
from dataclasses import replace
from decimal import Decimal as D
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import plan, quality
from .journal import Blocked, Journal, encode
from .runner import Admission, Executor, ReceiptStore, Reply, UncertifiedSource


class Clock:
    def __init__(self):
        self.wall = 1_800_000_000_000
        self.origin = self.wall
        self.boot = "synthetic-boot"

    def __call__(self):
        return self.wall, self.wall - self.origin, self.boot

    def wait(self, target):
        self.wall = max(self.wall, target)


class PowerLoss(BaseException):
    pass


class Harness(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "once"
        self.clock = Clock()
        self.identity = ("synthetic", "a" * 64, "b" * 64)
        self.journal = self.open(create=True)
        self.addCleanup(self.journal.lock.close)
        self.store = ReceiptStore(self.path / "bodies", plan.DAY)
        self.evidence = Admission(*(["offline simulation"] * 8))
        self.wire = []
        self.reply = Reply(200, b"[]")
        self.exec = self.executor(self.journal)

    def open(self, create=False):
        return Journal(self.path, *self.identity, self.clock, create=create)

    def executor(self, journal):
        return Executor(journal, self.store, self.transport, self.clock.wait,
                        UncertifiedSource(), lambda job, query: 1, 1200)

    def transport(self, job, query, timeout):
        self.wire.append((job.key, query, self.clock.wall, timeout))
        if isinstance(self.reply, BaseException):
            raise self.reply
        if self.reply == Reply(200, b"[]"):
            if job.kind == "book":
                return Reply(200, encode({"coin": "BTC", "time": self.clock.wall, "levels": [[], []]}))
            if job.kind == "snap":
                return Reply(200, encode({"time": self.clock.wall, "assetPositions": [],
                                          "marginSummary": {"accountValue": "10"}, "withdrawable": "10"}))
        return self.reply

    def prepare(self):
        self.assertTrue(self.exec.admit(self.evidence, lambda: True))
        self.exec.state["docs"] = ["synthetic-docs"]
        self.journal.save()
        self.clock.wait(self.exec.state["network_from"])

    def doc(self, job=plan.DOC_JOBS[0]):
        self.exec.request(job, {}, self.exec.state["network_until"])

    def test_denied_preflight_has_zero_requests(self):
        denied = replace(self.evidence, network=None, free_quota=None)
        self.exec.collect(denied, lambda: True, {}, lambda _: True)
        self.assertEqual(self.exec.state["status"], "BLOCKED")
        self.assertEqual(self.wire, [])

    def test_failed_or_overdue_offline_checks(self):
        def slow():
            self.clock.wait(self.exec.state["network_from"])
            return True
        self.assertFalse(self.exec.admit(self.evidence, slow))
        self.assertEqual(self.wire, [])

    def test_clock_and_lock(self):
        with self.assertRaises(Blocked):
            self.open()
        with self.assertRaises(FileExistsError):
            self.open(create=True)
        self.clock.boot = "different"
        with self.assertRaises(Blocked):
            self.journal.now()

    def test_corrupt_or_missing_checkpoint_cannot_restart(self):
        self.journal.lock.close()
        self.path.joinpath("state.json").write_text("{}")
        with self.assertRaises(Blocked):
            self.open()
        self.path.joinpath("state.json").unlink()
        with self.assertRaises(FileExistsError):
            self.open(create=True)

    def test_restart_after_reserve_spends_original_attempt(self):
        self.prepare()
        self.reply = PowerLoss()
        with self.assertRaises(PowerLoss):
            self.doc()
        before = self.exec.state["network_until"]
        self.journal.lock.close()
        with self.open() as restored:
            self.exec = self.executor(restored)
            self.exec.recover()
            self.reply = Reply(200, b"ok")
            self.doc()
            self.doc()
            self.assertEqual([x["status"] for x in restored.state["attempts"]], ["attempt_unknown", 200])
            self.assertEqual(restored.state["network_until"], before)
            self.assertEqual(len(self.wire), 2)

    def test_restart_after_body_write_recovers_without_resend(self):
        self.prepare()
        with patch.object(self.exec, "finish", side_effect=PowerLoss):
            with self.assertRaises(PowerLoss):
                self.doc()
        self.journal.lock.close()
        with self.open() as restored:
            self.exec = self.executor(restored)
            self.exec.recover()
            self.doc()
            self.assertEqual(self.exec.response(plan.DOC_JOBS[0])[0], b"[]")
            self.assertEqual(len(self.wire), 1)
            self.assertIn("sha256", restored.public()["attempts"][0])

    def test_retention_fixed_on_receipt(self):
        at = self.clock.wall
        self.store.put(1, Reply(200, b"body"), at)
        self.assertIsNotNone(self.store.get(1, at + plan.DAY - 1))
        self.assertIsNone(self.store.get(1, at + plan.DAY))
        self.assertFalse((self.store.directory / "1").exists())

    def test_empty_http_ok_and_unsupported_status_no_retry(self):
        self.prepare()
        self.reply = Reply(200, b"")
        self.doc()
        self.doc()
        self.reply = Reply(409, b"")
        self.doc(plan.DOC_JOBS[1])
        self.assertEqual(len(self.wire), 2)

    def test_temporary_retry_once_and_rate_limit_twice_stops(self):
        self.prepare()
        self.reply = Reply(503, b"")
        self.doc()
        self.assertEqual(self.wire[1][2] - self.wire[0][2], 2000)
        self.reply = Reply(429, b"", "10")
        self.doc(plan.DOC_JOBS[1])
        self.assertEqual(self.wire[3][2] - self.wire[2][2], 10000)
        self.assertEqual(self.exec.state["status"], "BLOCKED")
        self.doc(plan.DOC_JOBS[2])
        self.assertEqual(len(self.wire), 4)

    def test_invalid_rate_limit_header_stops(self):
        self.prepare()
        self.reply = Reply(429, b"", "11")
        self.doc()
        self.assertEqual(self.exec.state["status"], "BLOCKED")
        self.assertEqual(len(self.wire), 1)

    def test_403_during_docs_prevents_feed(self):
        self.reply = Reply(403, b"")
        self.exec.collect(self.evidence, lambda: True, {}, lambda _: "allow")
        self.assertEqual(self.exec.state["status"], "BLOCKED")
        self.assertEqual([key for key, *_ in self.wire], ["terms/0/0"])

    def test_attempt_ceilings_with_full_inventory(self):
        self.prepare()
        self.exec.state["cohort"] = [f"0x{i:040x}" for i in range(6)]
        self.exec.state["t"] = self.clock.wall
        for i, job in enumerate(plan.JOBS):
            query = {} if job.kind == "doc" else {"type": plan.TYPES[job.kind]}
            if job.kind not in {"doc", "feed", "book"}:
                query["user"] = self.exec.state["cohort"][job.index]
            self.reply = Reply(503 if i <= 18 else 200, b"[]")
            self.exec.request(job, query, self.exec.state["network_until"])
        self.assertEqual(len(self.wire), 112)
        log = self.exec.state["attempts"]
        self.assertEqual(sum(a["retry"] for a in log), 18)
        self.assertEqual(len({a["key"] for a in log}), 94)
        with self.assertRaises(Blocked):
            self.exec.send(plan.Job("recent", "recent", 0, 2), {}, 9999999999999)

    def test_useful_network_cutoff_and_slot_no_rollover(self):
        self.prepare()
        t = self.clock.wall
        self.exec.state["t"], self.exec.state["cohort"] = t, ["synthetic-address"]
        self.clock.wait(t + 80_001)
        self.exec.windows()
        books = [key for key, *_ in self.wire if key.startswith("book")]
        self.assertEqual(books, [f"book/{i}/0" for i in range(8, 12)])
        self.assertEqual(self.exec.state["rows"]["book/7/0"]["status"], "not_attempted")
        self.clock.wait(self.exec.state["network_until"] - 3999)
        self.doc()
        self.assertFalse(any(key.startswith("terms/") for key, *_ in self.wire))

    def test_incompatible_api_schema_stops_before_more_collection(self):
        self.prepare()
        self.reply = Reply(200, b'{"error":"unsupported schema"}')
        end = self.exec.state["network_until"]
        self.exec.request(plan.FEED, {"type": "recentTrades", "coin": "BTC"}, end)
        self.doc()
        self.assertEqual(len(self.wire), 1)
        self.assertEqual(self.exec.state["status"], "BLOCKED")

    def test_body_limit(self):
        self.prepare()
        self.reply = Reply(200, b"x" * (plan.BODY_LIMIT + 1))
        with self.assertRaises(Blocked):
            self.doc()
        self.assertEqual(self.exec.state["attempts"][0]["status"], "reserved")

    def test_no_feed_if_less_than_five_network_minutes_remain(self):
        self.prepare()
        self.clock.wait(self.exec.state["network_until"] - 5 * plan.MIN + 1)
        self.exec.collect(self.evidence, lambda: True, {}, lambda _: True)
        self.assertIsNone(self.exec.state["t"])
        self.assertEqual(self.wire, [])

    def test_rolling_weight_limit_and_address_scope(self):
        self.prepare()
        self.exec.weight_limit = 1
        self.doc()
        self.doc(plan.DOC_JOBS[1])
        self.assertEqual(len(self.wire), 1)
        self.exec.state["cohort"] = ["0x" + "0" * 40]
        with self.assertRaises(Blocked):
            self.exec.send(plan.S0[0], {"type": "clearinghouseState", "user": "0x" + "1" * 40},
                           self.exec.state["network_until"])

    def test_restart_after_reserve_for_feed_without_source_timestamp_blocks(self):
        self.prepare()
        self.reply = PowerLoss()
        with self.assertRaises(PowerLoss):
            self.exec.request(plan.FEED, {"type": "recentTrades", "coin": "BTC"},
                              self.exec.state["network_until"])
        self.journal.lock.close()
        with self.open() as restored:
            executor = self.executor(restored)
            executor.recover()
            self.assertEqual(restored.state["status"], "BLOCKED")
            self.assertIsNone(restored.state["t"])
            self.assertEqual(len(restored.state["attempts"]), 1)

    def test_checkpoint_remains_usable_at_calendar_deadline(self):
        denied = replace(self.evidence, network=None)
        self.exec.collect(denied, lambda: True, {}, lambda _: True)
        self.clock.wait(self.exec.state["until"])
        self.exec.finalize(self.exec.blocked_metrics())
        self.assertEqual(self.journal.read()["status"], "BLOCKED")
        self.assertEqual(self.journal.public()["rows"][plan.FEED.key]["status"], "not_attempted")

    def test_book_snapshot_cells_and_no_extra_pages(self):
        first, end = self.exec.state["network_from"], self.exec.state["network_until"]
        addresses = [f"0x{i + 1:040x}" for i in range(6)]

        def wire(job, query, timeout):
            result = []
            if job.kind == "feed":
                result = [dict(tid=i, time=first-100+i, coin="BTC", px="100", sz="1",
                               users=addresses[i*2:i*2+2]) for i in range(3)]
            elif job.kind == "snap":
                result = {"time": self.clock.wall, "marginSummary": {"accountValue": "10"},
                          "withdrawable": "10", "assetPositions": []}
            elif job.kind == "book":
                result = {"coin": "BTC", "time": self.clock.wall,
                          "levels": [[{"px": "10", "sz": "1"}], [{"px": "11", "sz": "1"}]]}
            self.wire.append((job.key, query, self.clock.wall, timeout))
            return Reply(200, encode(result))

        self.exec.transport = wire
        self.exec.collect(self.evidence, lambda: True,
                          dict.fromkeys(("terms", "info", "limits"), b"synthetic"), lambda _: ["synthetic"])
        self.assertEqual(self.exec.state["cohort"], addresses)
        self.assertEqual(self.exec.state["t"], first)
        self.assertEqual(len(self.wire), 61)  # 1+12+12+18+6+12, all continuations refused
        for key, _, sent, _ in self.wire:
            if key.startswith("book/"):
                self.assertEqual(sent, first + int(key.split("/")[1]) * 10000 + 5000)
            elif key.startswith("s0/"):
                self.assertLess(sent, first + 90000)
            elif key.startswith("s1/"):
                self.assertGreaterEqual(sent, first + 120000)
            elif key.startswith(("recent/", "funding/", "ledger/")):
                self.assertGreaterEqual(sent, first + 180000)
            self.assertLess(sent + 3999, end)
        metrics = self.exec.analyse()
        self.assertEqual(metrics["book"]["status"], "PASS")
        self.assertEqual(metrics["capital"]["status"], "INCONCLUSIVE")
        self.assertEqual(metrics["accounts"]["verified"], 0)
        self.exec.finalize(metrics)
        self.assertEqual(self.exec.state["status"], "INCONCLUSIVE")
        self.assertFalse(any(address in json.dumps(self.journal.public()) for address in addresses))


class Quality(unittest.TestCase):
    def test_fill_boundaries_all_assets_fees_and_funding(self):
        t = 1_800_000_000_000
        a, b = t + 30000, t + 125000
        unit = D("0.01")
        start = quality.Equity(a, "USDC", D(100), unit, {}, True, ("clock",))
        end = quality.Equity(b, "USDC", D("103.5"), unit,
                             {"ETH": quality.Position(D(1), D(1), unit)}, True, ("clock",))
        full = quality.Coverage(((a+1, b+1),), ("completeness",), True)
        rows = [quality.Event(a, "excluded", "USDC", D(99), unit),
                quality.Event(a+1, "eth", "USDC", D("-0.5"), unit, "ETH", D(1)),
                quality.Event(b+1, "excluded2", "USDC", D(99), unit)]
        funding = [quality.Event(b, "funding", "USDC", D(3), unit)]
        flows = {"recent": (full, rows), "funding": (full, funding), "ledger": (full, [])}
        self.assertEqual(quality.reconcile(start, end, flows, t)["result"], "verified")
        wrong = replace(end, value=D(105))
        self.assertEqual(quality.reconcile(start, wrong, flows, t)["result"], "failed")
        flows["recent"] = replace(full, ranges=((a+1, b),)), rows
        self.assertNotIn("residual", quality.reconcile(start, end, flows, t))
        flows["recent"] = full, rows
        self.assertEqual(quality.reconcile(start, replace(end, source_post_event=False), flows, t)["result"],
                         "unknown")

    def test_same_millisecond_dedup_without_skipping(self):
        row = dict(tid=1, time=10, coin="ETH", px="10", sz="1", oid=1)
        other = row | {"tid": 2}
        self.assertEqual(quality.unique_rows("recent", [[row, other], [row]], (0, 11)), [row, other])
        with self.assertRaises(ValueError):
            quality.unique_rows("recent", [[row], [row | {"px": "12"}]], (0, 11))
        self.assertEqual(quality.QueryWindow(True, True).bounds(1, 4), {"startTime": 1, "endTime": 3})
        self.assertFalse(quality.Coverage(((1, 2), (3, 5)), ("proof",), True).covers(1, 5))
        self.assertFalse(quality.Coverage(((1, 5),), (), True).covers(1, 5))

    def test_no_replacement_for_bad_market_pair(self):
        base = dict(time=10, coin="BTC", px="10", sz="1")
        addresses = [f"0x{i:040x}" for i in range(6)]
        rows = [base | {"tid": i, "users": addresses[2*i:2*i+2]} for i in range(3)]
        rows.insert(1, rows[0] | {"px": "11"})
        rows.append(base | {"tid": 8, "users": addresses[:2]})
        refs, cohort = quality.cohort(rows, 11)
        self.assertIsNone(refs[0])
        self.assertEqual(cohort, addresses[2:])

    def test_metric_with_fixed_denominator(self):
        self.assertEqual(quality.metric(6, 5, ["verified"] * 4)["status"], "INCONCLUSIVE")
        self.assertEqual(quality.metric(6, 5, ["verified"] * 5 + ["failed"], any_failure=True)["status"], "FAIL")
        self.assertEqual(quality.metric(6, 5, ["failed", "failed"])["status"], "FAIL")
        self.assertEqual(quality.metric(6, 5, ["verified"] * 5, "denied")["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
