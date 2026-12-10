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


def runtime_fixture():
    import json
    legacy = fixture()
    record = {key: legacy[key] for key in ("proposal", "proposal_sha256")}
    record.update(protocol_version=3, runtime_evidence={"interface": "managed_collaboration", "batches": []})
    for phase in ("initial", "final"):
        rows = []
        for batch, roles in enumerate(BATCHES, 1):
            events = []
            parsed = []
            statuses = {}
            for role in roles:
                name = f"/root/fixture_{phase}_{role}"
                events.append(dict(event="spawn_agent", role=role, agent_name=name, fork_turns="none"))
                statuses[name] = "running"
                ballot = dict(role=role, proposal_sha256=record["proposal_sha256"], vote="YES",
                              rationale="synthetic test", evidence=[], objections=[])
                if phase == "final":
                    ballot["initial_round_sha256"] = record["initial_round_sha256"]
                parsed.append(dict(event="FINAL_ANSWER", sender=name, payload=json.dumps(ballot)))
                rows.append(dict(ballot, agent_name=name, batch=batch))
            events += [dict(event="list_agents", statuses=statuses), *parsed,
                       dict(event="list_agents", statuses=dict.fromkeys(statuses, "completed"))]
            record["runtime_evidence"]["batches"].append(dict(phase=phase, batch=batch, events=events))
        record[phase] = rows
        if phase == "initial":
            record["initial_round_sha256"] = ballot_digest(rows)
    return record


class RuntimeTest(unittest.TestCase):
    def test_real_interface_shape_unanimous(self):
        self.assertEqual(evaluate(runtime_fixture())["status"], "UNANIMOUS_RECORDED")

    def test_dissent_and_abstention(self):
        import json
        for vote in ("NO", "ABSTAIN"):
            record = runtime_fixture()
            record["final"][0]["vote"] = vote
            event = record["runtime_evidence"]["batches"][4]["events"][5]
            ballot = json.loads(event["payload"])
            ballot["vote"] = vote
            event["payload"] = json.dumps(ballot)
            self.assertEqual(evaluate(record)["dissent"], {"chair": vote})
            self.assertEqual(evaluate(record)["status"], "OWNER_REVIEW")

    def test_missing_ballot(self):
        record = runtime_fixture()
        record["final"].pop()
        self.assertEqual(evaluate(record)["status"], "BLOCKED")

    def test_no_parallel_snapshot(self):
        record = runtime_fixture()
        record["runtime_evidence"]["batches"][0]["events"][4]["statuses"].pop("/root/fixture_initial_chair")
        self.assertEqual(evaluate(record)["status"], "BLOCKED")

    def test_reused_name(self):
        record = runtime_fixture()
        record["runtime_evidence"]["batches"][4]["events"][0]["agent_name"] = "/root/fixture_initial_chair"
        self.assertIn("reused canonical", evaluate(record)["reason"])

    def test_inherited_context(self):
        record = runtime_fixture()
        record["runtime_evidence"]["batches"][0]["events"][0]["fork_turns"] = "all"
        self.assertEqual(evaluate(record)["status"], "BLOCKED")

    def test_invalid_sender_or_modified_ballot(self):
        record = runtime_fixture()
        record["runtime_evidence"]["batches"][0]["events"][5]["sender"] = "/root/someone_else"
        self.assertEqual(evaluate(record)["status"], "BLOCKED")
        record = runtime_fixture()
        record["final"][0]["rationale"] = "replaced"
        self.assertEqual(evaluate(record)["status"], "BLOCKED")

    def test_missing_completion_or_wrong_batch_order(self):
        record = runtime_fixture()
        record["runtime_evidence"]["batches"][0]["events"][-1]["statuses"].clear()
        self.assertEqual(evaluate(record)["status"], "BLOCKED")
        record = runtime_fixture()
        batches = record["runtime_evidence"]["batches"]
        batches[0], batches[1] = batches[1], batches[0]
        self.assertEqual(evaluate(record)["status"], "BLOCKED")

    def test_changed_initial_packet(self):
        record = runtime_fixture()
        record["initial_round_sha256"] = "unrelated"
        self.assertEqual(evaluate(record)["status"], "BLOCKED")
        record = runtime_fixture()
        record["final"][0]["initial_round_sha256"] = "unrelated"
        self.assertEqual(evaluate(record)["status"], "BLOCKED")
