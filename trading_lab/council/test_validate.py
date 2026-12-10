import hashlib
import unittest
from .validate import BATCHES, ROLES, ballot_digest, evaluate

def fixture():
    # Synthetic test only. Never publish as a real meeting.
    proposal = "test proposal"
    digest = hashlib.sha256(proposal.encode()).hexdigest()
    def ballots(phase, hour):
        return [dict(role=r, batch=i, thread_id=f"fixture-{phase}-{r}",
                     proposal_sha256=digest, vote="YES", rationale="test",
                     evidence=[], objections=[],
                     started_at=f"2026-01-01T{hour:02d}:{i*2:02d}:00Z",
                     finished_at=f"2026-01-01T{hour:02d}:{i*2+1:02d}:00Z")
                for i, batch in enumerate(BATCHES, 1) for r in batch]
    initial = ballots("initial", 0)
    final = ballots("final", 1)
    for row in final:
        row["initial_round_sha256"] = ballot_digest(initial)
    return dict(protocol_version=2, proposal=proposal, proposal_sha256=digest,
                runtime_evidence="synthetic test", initial=initial, final=final)

class CouncilTest(unittest.TestCase):
    def test_unanimous(self):
        self.assertEqual(len(ROLES), 13)
        self.assertEqual(evaluate(fixture())["status"], "UNANIMOUS_RECORDED")
    def test_dissent(self):
        for vote in ("NO", "ABSTAIN"):
            r = fixture()
            r["final"][0]["vote"] = vote
            self.assertEqual(evaluate(r)["status"], "OWNER_REVIEW")
    def test_missing_duplicate(self):
        r = fixture()
        r["final"].pop()
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
        r = fixture()
        r["initial"][0]["thread_id"] = r["initial"][1]["thread_id"]
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_nonparallel(self):
        r = fixture()
        r["initial"][0]["finished_at"] = "2026-01-01T00:02:20Z"
        r["initial"][1]["started_at"] = "2026-01-01T00:02:30Z"
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_overlapping_batches(self):
        r = fixture()
        r["initial"][4]["started_at"] = "2026-01-01T00:02:30Z"
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_wrong_batch(self):
        r = fixture()
        r["initial"][0]["batch"] = 2
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_changed_proposal_or_role(self):
        r = fixture()
        r["proposal"] = "different"
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
        r = fixture()
        r["final"][0]["role"] = "unknown"
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_thread_reuse(self):
        r = fixture()
        r["final"][0]["thread_id"] = r["initial"][0]["thread_id"]
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_unresolved_objection(self):
        r = fixture()
        r["final"][0]["objections"] = ["missing data"]
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_early_final(self):
        r = fixture()
        for row in r["final"]:
            row["started_at"] = row["started_at"].replace("T01:", "T00:")
            row["finished_at"] = row["finished_at"].replace("T01:", "T00:")
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_changed_initial_packet(self):
        r = fixture()
        r["initial"][0]["rationale"] = "changed"
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
    def test_old_protocol(self):
        r = fixture()
        del r["protocol_version"]
        self.assertEqual(evaluate(r)["status"], "BLOCKED")
