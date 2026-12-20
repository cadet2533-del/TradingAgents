"""Reconcile evidence for the frozen 019 checkpoint. No network, market reader or authority to run."""
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[3]
RUNNER = HERE.parent / "runner"
KEY = "binance_futures/2026-09-02/12/BTCUSDT_orderbook.parquet"
CHECKPOINT = "7d3ee01be6d78a1155eb2f075fa16312ba34abd3"
BASE = "109d5bd653592dad9a513352eace838f4498e38a"
SCHEMA_018 = ("received_time event_time transaction_time symbol event_type first_update_id "
              "final_update_id prev_final_update_id last_update_id side price quantity order_count").split()
FIELDS_SEARCHED = ["event_type", "first_update_id", "final_update_id", "prev_final_update_id",
                   "last_update_id", "received_time"]


def require(condition, label):
    if not condition:
        raise ValueError(label)


def calendar_limits(days):
    minutes = days * 1440
    return {"days": days, "grid": minutes,
            "missing_at_most_if_99pct": minutes // 100,
            "missing_at_most_if_99_9pct": minutes // 1000}


def build():
    inputs = {}

    def record(path):
        data = path.read_bytes()
        inputs[str(path.relative_to(LAB))] = sha256(data).hexdigest()
        return data

    def load(path):
        return json.loads(record(path))

    d = load(RUNNER / "decision.json")
    qual = {x["key"]: x for x in load(RUNNER / "qualification.json") if "key" in x}
    scope = {x["label"]: x for x in load(RUNNER / "scope-receipts.json")}
    excerpts = load(HERE / "excerpts.json")["evidence"]
    plan = record(RUNNER / "PLAN.md").decode()
    for path in ("PROJECT_GATES.md", "data.py", "settings.py", "futures/archive.py",
                 "futures/study.py", "futures/summary.py", "futures/features.py", "futures/replay.py",
                 "g1_cycle/market.py", "results/research/018-archive-qualification/alternatives-2026-12-14.md"):
        record(LAB / path)
    for name in ("format_checks.py", "test_format.py", "qualify.py", "scope.py"):
        record(RUNNER / name)
    require(d["source_key"] == KEY and KEY in plan, "scope changed")
    require(d["data_admission"] == "BLOCKED" and d["g0"] == "NOT RUN", "checkpoint changed")
    require(all(v in ("NOT RUN", None) for v in d["file"].values()), "unexpected observation")
    require(d["data_experiments"] == {"allowed_if_admitted": 1, "started": 0, "source_file_head": 0,
                                    "source_file_get": 0, "received_file_bytes": 0}, "attempt ledger changed")
    jobs = {j["id"]: j for j in (load(RUNNER / name) for name in ("job.json", "scope-job.json"))}
    for excerpt, receipt in zip(excerpts, (qual["provider_terms"], scope["provider_binance_origin"]), strict=True):
        job = jobs[excerpt["job_id"]]
        require(job["started_at"][:10] == receipt["utc"][:10], "job date")
        for a, b in (("source", "url"), ("recorded_utc", "utc"), ("document_sha256", "sha256")):
            require(excerpt[a] == receipt[b], "document reference")
    # Crosswalk only the names in the prior USD-M inventory. No prices or raw ZIPs.
    manifest = load(LAB / "results/futures/manifest.json")
    names = list(manifest["archive_sha256"])
    month = KEY.split("/")[1][:7]
    companion = sorted(n for n in names if "/BTCUSDT/" in n and n.endswith(month + ".zip"))
    mentioned = qual["provider_orderbook"]["known_fields_mentioned"]
    bounds = d["bounds"]
    require("до 8 минут" in plan and "2 минуты" in plan, "revisit time split")
    remaining = min(8*60, bounds["runner_seconds"] - d["job_elapsed_seconds_sum"])
    rows = d["source_documented_rows_unverified"]
    require(type(rows) is int and rows > 0 and remaining > 0, "bounds")
    return {
        "scope": "019_documentary_only_no_authority", "checkpoint": CHECKPOINT, "basis": BASE,
        "key": KEY, "checkpoint_attempts": d["data_experiments"],
        "document_limits": {
            "general_terms_http": [qual["exchange_terms"]["http"], scope["upstream_terms_canonical"]["http"]],
            "origin_filtered_lines": scope["provider_binance_origin"]["excerpt_count"],
            "corrections_filtered_lines": scope["provider_archive_scope"]["excerpt_count"],
            "fields_listed_in_018": len(SCHEMA_018),
            "fields_searched_in_019": len(FIELDS_SEARCHED),
            "mentioned_in_filter": mentioned,
            "searched_without_match": sorted(set(FIELDS_SEARCHED) - set(mentioned)),
            "not_searched": sorted(set(SCHEMA_018) - set(FIELDS_SEARCHED)),
        },
        "prior_inventory_only": {
            "source": manifest["source"], "classes": sorted({x.split("/")[0] for x in names}),
            "same_symbol_month": companion,
            "019_filename_in_legacy_inventory": any(x.split("/")[-1] == KEY.split("/")[-1] for x in names)
        },
        "if_documented_row_count_holds": {
            "rows_unverified": rows,
            "max_total_wire_bytes_per_row": round(bounds["wire_file_bytes"] / rows, 6),
            "max_outer_plus_inner_bytes_per_row": round(bounds["decompression_total_bytes"] / rows, 6),
            "max_job_seconds": remaining,
            "minimum_mean_rows_per_second_whole_job_ceiling": (rows + remaining - 1) // remaining,
            "one_32_byte_digest_per_row_bytes_without_index": 32 * rows,
        },
        "calendar_arithmetic_only": [calendar_limits(i) for i in range(28, 32)],
        "inputs_sha256_relative_to_trading_lab": inputs,
    }


if __name__ == "__main__":
    print(json.dumps(build(), indent=2, sort_keys=True, ensure_ascii=False))
