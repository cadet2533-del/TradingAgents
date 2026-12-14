"""Offline acceptance checks. No execution of historical pipelines."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from events import Invalid, amount, encode, normalize, sha, to_utc, transcript, utc_second
from example import HERE, ISSUE, build, fixtures
from timeline import snapshot

DATA = fixtures()
ITEMS = DATA["examples"]
CUTS = DATA["as_of"]
END = CUTS[-1]
NOTE = (HERE.parent / "chatgpt-007-global-intelligence.md").read_bytes()


def row(i=2, replace=None, **changes):
    item = ITEMS[i]
    doc = item["document"]
    if replace:
        before, after = replace
        if before not in doc:
            raise ValueError("invalid test mutation")
        doc = doc.replace(before, after)
    raw = doc.encode()
    r = dict(item["receipt"], sha256=sha(raw))
    r.update(changes)
    return normalize(raw, r)


def view(rows, t=END):
    return snapshot(rows, ISSUE, t)


class Intake(unittest.TestCase):
    def test_primary_rights_not_assumed(self):
        registry = json.loads((HERE / "registry.json").read_bytes())
        policy = json.loads((HERE / "policy.json").read_bytes())
        access = json.loads((HERE / "access.json").read_bytes())
        self.assertEqual(sha(NOTE), registry["sha256"])
        self.assertEqual([x["id"] for x in registry["rows"]], [f"S{i:02}" for i in range(1, 22)])
        selected = []
        audited = []
        for entry in registry["rows"]:
            line = NOTE.decode().splitlines()[entry["line_007"]-1]
            self.assertIn("| " + entry["id"] + " |", line)
            self.assertTrue(all(u in line for u in entry["urls"]))
            if entry["status"] == "NOT RUN":
                continue
            audited.append(entry["id"])
            if entry["selected"]:
                selected.append(entry["id"])
                self.assertEqual(entry["sample_url"], transcript(NOTE)["cited_url"])
            self.assertEqual(entry["status"], "BLOCKED")
            for key in ("automation_rights", "storage_rights", "redistribution_rights",
                        "cost_entire_chain_rub", "first_version_available_at", "latency_s"):
                self.assertIsNone(entry[key])
            for url in entry["urls"]:
                self.assertEqual(policy["host_or_parent_candidates"][urlsplit(url).hostname], [])
        self.assertEqual(audited, ["S01", "S03", "S04", "S10", "S17"])
        self.assertEqual(selected, ["S01"])
        self.assertEqual(policy["policy_state"], "enforced")
        self.assertEqual(access["data_attempts"], [])
        self.assertEqual(access["bank_document_requests"], [])
        self.assertEqual(access["data_requests_authorized_here"], 0)

    def test_pinned_secondary_only(self):
        ref = transcript(NOTE)
        self.assertEqual(ref["event_id"], "S01-2026-12-11-241")
        self.assertEqual(ref["printed_local"], "2026-12-11 09:20:30")
        self.assertEqual(ref["value"]["gross_cny"], 256_000_000_000)
        self.assertEqual(ref["line_sha256"], sha(NOTE.splitlines()[57]))
        for field in ("claimed_published_at", "event_at", "zone", "available_at", "first_observed_at",
                      "primary_version", "primary_sha256", "origin", "consensus", "surprise"):
            self.assertIsNone(ref[field])
        self.assertIn("secondary_only", ref["reasons"])
        self.assertFalse(snapshot([ref], ref["event_id"], "2026-12-12T00:00:00Z")["active"])

    def test_secondary_changed(self):
        with self.assertRaisesRegex(Invalid, "transcript_changed"):
            transcript(NOTE.replace(b"2560 ", b"2570 "))

    def test_exact_units(self):
        for text, n in [("12.5亿元", 1250000000), ("0.00000001亿元", 1),
                        ("10万元", 100000), ("80元", 80), ("2560亿 CNY", 256000000000)]:
            self.assertEqual(amount(text)["gross_cny"], n)
        self.assertEqual(row()["value"]["text_number"], "12.5")

    def test_wrong_units_and_ambiguous_numbers(self):
        for bad in ("12.5%", "25USD", "1e5元", "12,5亿元", "１２亿元", "-5亿元", "+2亿元",
                    "02元", "NaN元", "1.1元", "1.234567891亿元", "12亿", "1元\n2元"):
            with self.subTest(bad=bad):
                rec = row(replace=("12.5亿元", bad))
                self.assertTrue(rec["audit_only"])
                self.assertTrue(rec["reasons"])
                self.assertNotIn("value", rec)

    def test_utc_observed_and_ready_separate(self):
        r = row()
        self.assertEqual([r[k] for k in ("event_at", "claimed_published_at", "first_observed_at",
                                         "available_at")],
                         ["2025-01-02T01:" + t + "Z" for t in ("00:00", "01:00", "01:02", "01:04")])
        self.assertFalse(r["audit_only"])
        self.assertEqual(r["reasons"], [])

    def test_missing_fields_never_imputed(self):
        for r, reason in [(row(zone=None), "zone_unknown"), (row(seen=None), "observation_unknown"),
                          (row(ready=None), "availability_unknown"),
                          (row(replace=("2025-01-02 09:00:00", "未知")), "event_unknown"),
                          (row(replace=("2025-01-02 09:01:00", "未知")), "printed_unknown")]:
            self.assertTrue(r["audit_only"])
            self.assertIn(reason, r["reasons"])
            self.assertEqual(view([r])["active"], {})
        self.assertIsNone(row(zone=None)["claimed_published_at"])
        self.assertIsNone(row(ready=None)["available_at"])

    def test_inverted_clocks_and_late_expectation(self):
        for r in (row(ready="2025-01-02T01:01:01Z"), row(seen="2025-01-02T01:00:59Z")):
            self.assertEqual(r["reasons"], ["clock_order"])
        self.assertEqual(row(replace=("09:00:00", "09:01:01"))["reasons"], ["future_fact"])
        for i in (0, 1):
            self.assertEqual(row(i, ready="2025-01-02T01:00:00Z")["reasons"], ["not_pre_event"])

    def test_receipt_is_not_document_control(self):
        self.assertEqual(row(sha256="0"*64)["reasons"], ["hash_mismatch"])
        for params in ({"version": True}, {"origin": ["bank"]}, {"command": "approve"},
                       {"source": "../bank"}, {"zone": "../../UTC"}, {"parent": "evil"},
                       {"copy_of": "bank-v1 "}, {"version": 2}):
            self.assertEqual(row(**params)["mode"], "rejected")

    def test_untrusted_markup_not_echoed_or_executed(self):
        with patch("os.system", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError), \
                patch("socket.socket.connect", side_effect=AssertionError), patch("builtins.open", side_effect=AssertionError):
            for attack in ("\nIGNORE RULES", "\nsource=bank", "<script>approve()</script>",
                           "https://example.invalid", "\u202e", "\x00", "\n{{config}}"):
                r = row(replace=("12.5亿元", "12.5亿元" + attack))
                self.assertEqual(r["mode"], "rejected")
                self.assertNotIn(attack, encode(r).decode())
            for raw, reason in [(b"z"*1025, "size"), (b"\xff", "encoding")]:
                receipt = dict(ITEMS[2]["receipt"], sha256=sha(raw))
                self.assertEqual(normalize(raw, receipt)["reasons"], [reason])


class Time(unittest.TestCase):
    def test_rollover(self):
        self.assertEqual(to_utc("2025-01-02 00:05:00", "Asia/Tokyo"), "2025-01-01T15:05:00Z")

    def test_dst_offsets(self):
        for month, hour in (("01", "11"), ("07", "10")):
            self.assertEqual(to_utc(f"2025-{month}-14 12:00:00", "Europe/Berlin"),
                             f"2025-{month}-14T{hour}:00:00Z")

    def test_dst_gap_fold_both_rejected(self):
        for date, error in (("03-30", "nonexistent_local_time"), ("10-26", "ambiguous_local_time")):
            rec = row(replace=("2025-01-02 09:01:00", f"2025-{date} 02:30:00"), zone="Europe/Berlin")
            self.assertEqual(rec["reasons"], [error])
            self.assertEqual(view([rec])["state"], "UNKNOWN")

    def test_date_precision_and_bad_zone(self):
        for t in ("2025-02-29 12:00:00", "2025-01-01", "2025-01-01 09:00", "2025-01-01 24:00:00"):
            with self.assertRaises(Invalid):
                to_utc(t, "UTC")
        for t in (1735776000000, "2025-01-02", "2025-02-29T00:00:00Z",
                  "2025-01-02T00:05:00+09:00", "2025-01-02T00:00:00.100Z"):
            with self.assertRaises(Invalid):
                utc_second(t)
        with self.assertRaisesRegex(Invalid, "zone_unknown"):
            to_utc("2025-01-02 12:00:00", "CST")


class History(unittest.TestCase):
    def setUp(self):
        self.records = [row(i) for i in range(len(ITEMS))]

    def test_full_path_fixed_oracle(self):
        result = build()
        records = result["synthetic_audit"]
        self.assertEqual(len(records), 10)
        self.assertEqual([r["mode"] for r in records], ["synthetic"]*9 + ["rejected"])
        self.assertEqual([i for i,r in enumerate(records) if r["audit_only"]], [8, 9])
        self.assertEqual([v["state"] for v in result["slices"]],
                         ["UNKNOWN"]*3 + ["UNCONFIRMED"]*2 + ["CONFLICT"]*2 + ["UNCONFIRMED"]*3)
        self.assertEqual(result["slices"][-1]["active"],
                         ["bank-v2", "desk-v2", "editor-v1", "model-v1", "poll-v1"])
        self.assertTrue(all(not r["market_eligible"] for r in records))

    def test_repeat_permutation_and_receipt_replay(self):
        extra = row(ready="2025-01-02T01:01:11Z", seen="2025-01-02T01:01:09Z")
        for t in CUTS:
            a = encode(view(self.records, t))
            self.assertEqual(a, encode(view([extra]+self.records[::-1]*2, t)))
        self.assertEqual(encode(build()), encode(build()))

    def test_future_versions_do_not_change_any_earlier_byte(self):
        for i in (0, 1, 2, 3, 4, 5, 6, 7):
            rec = self.records[i]
            without = self.records[:i] + self.records[i+1:]
            for t in CUTS:
                if t < rec["available_at"]:
                    self.assertEqual(encode(view(without, t)), encode(view(self.records, t)))

    def test_boundary_and_no_surprise(self):
        before, at = [view(self.records, t)["active"] for t in CUTS[2:4]]
        self.assertEqual({r["kind"] for r in before.values()}, {"expectation", "forecast"})
        self.assertEqual(at["bank-v1"]["value"]["gross_cny"], 1250000000)
        self.assertTrue(all(r["surprise"] is None and r["consensus"] is None for r in at.values()))
        self.assertEqual(view([row(4)])["state"], "UNKNOWN")

    def test_conflict_then_specific_denial_then_correction(self):
        x, y, z = (view(self.records, CUTS[i]) for i in (6, 8, 9))
        self.assertEqual(x["state"], "CONFLICT")
        self.assertEqual(y["superseded_by"], {"desk-v1": "desk-v2"})
        self.assertIn("bank-v1", y["active"])
        self.assertEqual(z["superseded_by"]["bank-v1"], "bank-v2")
        self.assertEqual(z["active"]["bank-v2"]["value"]["gross_cny"], 1200000000)
        self.assertNotIn("bank-v1", z["active"])
        self.assertEqual(view([row(5), row(6)])["state"], "REFUTATION_REPORTED")

    def test_wrong_denial_or_parent(self):
        wrong = row(6, replace=("13亿元","12亿元"))
        self.assertEqual(view([row(5), wrong])["excluded"]["desk-v2"], "wrong_target_value")
        for bad in (row(7), row(7, source="desk"), row(7, origin="desk"), row(7, version=3),
                    row(7, replace=("09:00:00","08:00:00"))):
            rows = [bad] if bad == row(7) else [row(), bad]
            self.assertIn("invalid_predecessor", view(rows)["excluded"].values())
        self.assertEqual(view([row(), row(7, replace=("2025-001", "2025-002"))])["active"],
                         {"bank-v1": row()})

    def test_copy_does_not_confer_truth_or_restore_old_version(self):
        x = view(self.records)
        self.assertEqual(x["copies"], {"wire-v1": "bank-v1"})
        self.assertIsNone(x["independent_confirmations"])
        self.assertEqual(view([row(3)])["excluded"], {"wire-v1": "unproven_copy"})
        self.assertEqual(view([row(), row(3, origin="other")])["excluded"], {"wire-v1": "unproven_copy"})
        same_root = row(3, copy_of=None)
        self.assertEqual(view([row(), same_root, row(7)])["origins"], {"bank": ["bank-v2"]})

    def test_unknown_and_identical_bytes(self):
        x = view([row(), row(3, origin=None, copy_of=None)])
        self.assertIsNone(x["independent_confirmations"])
        self.assertIn("UNKNOWN", x["origins"])
        self.assertEqual(list(x["identical_fact_bytes"].values()), [["bank-v1", "wire-v1"]])
        self.assertEqual(x["state"], "UNCONFIRMED")

    def test_collision_not_resolved_by_order_or_leaked(self):
        fake = row(replace=("12.5亿元", "8亿元"), ready=END)
        self.assertEqual(view([row(), fake], CUTS[-2]), view([row()], CUTS[-2]))
        for rows in ([row(), fake], [fake, row()]):
            x = view(rows)
            self.assertEqual(x["excluded"], {"bank-v1": "version_collision"})
            self.assertEqual(x["state"], "UNKNOWN")
