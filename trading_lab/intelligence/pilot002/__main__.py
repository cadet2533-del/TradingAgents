"""Render a frozen pre-start admission assessment without opening the network."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from . import plan
from .journal import encode
from .quality import metric

DOC = "trading_lab/results/council/"


def assess(observation, root):
    hosts = {"api.hyperliquid.xyz", "hyperliquid.gitbook.io"}
    policy = observation["network_policy"]
    required = {
        "network_policy": policy.get("mode") == "restricted" and policy.get("state") == "enforced"
        and hosts.issubset(policy["effective_allowed_hosts"]),
        # The provider status does not attest these. A primary source and an
        # independently verified custody/compute arrangement are required.
        "source_permission_and_current_weights": False,
        "enforced_raw_response_expiry_after_interruption": False,
        "free_executor_and_zero_overrun": False,
        "durable_live_checkpoint_and_resource_envelope": False,
    }
    blocked = [name for name, confirmed in required.items() if not confirmed]
    reason = "unverified mandatory admission before S: " + ", ".join(blocked)
    return {
        "schema": 1, "status": "BLOCKED", "pilot_started": False, "S": None, "T": None,
        "run_id": None, "reason": reason, "revision": plan.REVISION, "plan_sha256": plan.PLAN_HASH,
        "protocol_sha256": sha256((root / (DOC + "002-revised-proposal.md")).read_bytes()).hexdigest(),
        "approval_sha256": sha256((root / (DOC + "002-owner-execution-approval.md")).read_bytes()).hexdigest(),
        "required_hosts": sorted(hosts), "missing_hosts": sorted(hosts - set(policy["effective_allowed_hosts"])),
        "conditions": required,
        "rows": {key: {"status": "not_attempted", "reason": "pre-start admission blocked"}
                 for key in plan.BY_KEY},
        "metrics": {name: metric(expected, threshold, blocked=reason)
                    for name, expected, threshold in (("reference", 3, 3), ("accounts", 6, 5),
                                                      ("book", 12, 10), ("capital", 6, 5))},
        "pilot_resources": {"addresses": 0, "http_attempts": 0, "retries": 0, "received_bytes": 0,
                            "cpu_s": None, "peak_rss_bytes": None, "cost_rub": 0},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider_observation", type=Path)
    args = parser.parse_args()
    observation = json.loads(args.provider_observation.read_bytes())
    print(encode(assess(observation, Path.cwd())).decode(), end="")


if __name__ == "__main__":
    main()
