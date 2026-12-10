import copy
import hashlib
import unittest
from .validate import ROLES, evaluate

def fixture():
    # Synthetic test only. Never publish as a real meeting.
    proposal = "test proposal"
    digest = hashlib.sha256(proposal.encode()).hexdigest()
    def ballots(start, end):
        return [dict(role=r, thread_id="fixture-"+r, proposal_sha256=digest, vote="YES",
                     rationale="test", evidence=[], objections=[], started_at=start, finished_at=end)
                for r in sorted(ROLES)]
    return dict(proposal=proposal, proposal_sha256=digest, runtime_evidence="synthetic test",
                initial=ballots("2026-01-01T00:00:00Z","2026-01-01T00:01:00Z"),
                final=ballots("2026-01-01T00:02:00Z","2026-01-01T00:03:00Z"))

class CouncilTest(unittest.TestCase):
    def test_unanimous(self):
        self.assertEqual(len(ROLES),13)
        self.assertEqual(evaluate(fixture())["status"],"UNANIMOUS_RECORDED")
    def test_dissent(self):
        for vote in ("NO","ABSTAIN"):
            r=fixture()
            r["final"][0]["vote"]=vote
            self.assertEqual(evaluate(r)["status"],"OWNER_REVIEW")
    def test_missing_duplicate(self):
        r=fixture()
        r["final"].pop()
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
        r=fixture()
        r["initial"][0]["thread_id"]=r["initial"][1]["thread_id"]
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
    def test_nonparallel(self):
        r=fixture()
        r["initial"][0]["finished_at"]="2026-01-01T00:00:30Z"
        r["initial"][1]["started_at"]="2026-01-01T00:00:40Z"
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
    def test_changed_proposal_or_role(self):
        r=fixture()
        r["proposal"]="different"
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
        r=fixture()
        r["final"][0]["thread_id"]="new"
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
    def test_unresolved_objection(self):
        r=fixture()
        r["final"][0]["objections"]=["missing data"]
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
    def test_early_final(self):
        r=fixture()
        r["final"][0]["started_at"]="2026-01-01T00:00:30Z"
        self.assertEqual(evaluate(r)["status"],"BLOCKED")
