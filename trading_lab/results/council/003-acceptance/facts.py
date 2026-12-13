"""Recalculate material claims offline. No transport, model or pilot run."""
from collections import Counter
import csv
import hashlib
import json
from math import comb
from pathlib import Path
import sys
from types import SimpleNamespace
from audit import check, git, digest, decode, REV

sys.path.insert(0, str(Path.cwd()))
from trading_lab.intelligence.pilot002 import plan, quality
from trading_lab.intelligence.pilot002.runner import Executor
from trading_lab.intelligence.pilot002.journal import Journal


def frozen(path):
    return git("show", "7fd0e80:trading_lab/" + path)


def controls():
    actions = "results/intelligence/pilot002/actions/"
    for line in frozen(actions + "SHA256SUMS").decode().splitlines():
        target, path = line.split("  ", 1)
        check(digest(git("show", REV + ":" + path)) == target, path)
    admission = decode(frozen(actions + "admission.json"))
    proposal = "trading_lab/results/council/002-revised-proposal.md"
    check(git("show", plan.REVISION + ":" + proposal) == Path(proposal).read_bytes(), proposal)
    check(not admission["pilot_started"] and admission["hyperliquid_http_attempts"] == 0
          and not admission["reserved_live_execution_consumed"], "admission")
    check(len(plan.BY_KEY) == plan.FIRST_LIMIT == 3+1+12+12+36+6+24 == 94
          and plan.RETRY_LIMIT == 18 and plan.TOTAL_LIMIT == 112, "inventory")
    cases = []
    # Abstract inputs at aggregation boundary, NOT simulated HTTP evidence.
    for count, failed, stop in [(4, False, False), (5, False, False), (6, False, False),
                                (6, True, False), (5, False, True)]:
        keys = [0, 1, 2, 3, 4 % count, 5 % count]
        feed = [dict(tid=i, time=100+i, coin="BTC", sz=1, px=1,
                     users=[f"0x{v+1:040x}" for v in keys[2*i:2*i+2]]) for i in range(3)]
        refs, cohort = quality.cohort(feed, 500)
        check(len(cohort) == count, "size")
        fills = {}
        for row in feed:
            for address, side in zip(row["users"], ("B", "A")):
                fills.setdefault(address, []).append(dict(row, side=side))
        sides = [quality.reference_result(ref, fills, {}) for ref in refs]
        check(sides == ["verified"] * 3, "three valid pairs")
        ok = ["verified"] * count
        capital = ok if not failed else ok[:-1]+["failed"]
        metrics = dict(reference=quality.metric(3, 3, sides),
                       accounts=quality.metric(6, 5, ok),
                       capital=quality.metric(6, 5, capital, any_failure=True),
                       book=quality.metric(12, 10, ["verified"]*10))
        state = dict(start=0, until=10, analysis_until=1, status="RUNNING", rows={},
                     cohort=cohort, anchor=None, halt="test stop" if stop else None,
                     attempts=[dict(status=200, sha256="synthetic", retry=False, weight=1)])
        journal = SimpleNamespace(state=state, now=lambda: 2, save=lambda: None)
        Executor(journal, None, None, None, None, None, None).finalize(metrics)
        public = Journal.public(journal)
        expected = "BLOCKED" if stop else "FAIL" if failed else (
            "INCONCLUSIVE" if count < 5 else "PASS")
        check(public["status"] == expected and public["cohort_size"] == count, "aggregation")
        cases.append(dict(cohort=count, failed_pair=failed, halt=stop,
                          metric_counts=metrics["capital"], aggregate=public["status"],
                          inferred_scale_ceiling="INCONCLUSIVE" if count < 6 else "full size",
                          published_fields=sorted(public)))
    return dict(offline_run=decode(frozen(actions+"run.json")), admission=admission,
                document_hash=digest(Path(proposal).read_bytes()), tests=cases)


def history():
    names = []
    for suffix in ["", "-batch-01", "-final-batch-04-attempt-01"]:
        obj = decode(frozen("results/council/002-first-meeting-v3"+suffix+".json"))
        events = obj.get("events") or [e for batch in obj["runtime_evidence"]["batches"]
                                       for e in batch["events"]]
        batch = [e["agent_name"] for e in events if e["event"] == "spawn_agent"]
        if not suffix:
            final = {b["role"]: b["vote"] for b in obj["final"]}
            shifts = Counter(b["vote"]+"->"+final[b["role"]] for b in obj["initial"])
            check(shifts["YES->ABSTAIN"] == 11, "paired role count")
            check(set(batch) == {b["agent_name"] for b in obj["initial"]+obj["final"]}, "v3")
        if "attempt" in suffix:
            check(not obj["accepted_ballots"], "aborted attempt")
        names.append(batch)
    check([len(v) for v in names] == [26, 4, 3] and len(set(sum(names, []))) == 33, "counts")
    return dict(spawns_002=names, transitions=dict(shifts), relative_excess=7/26, fraction_outside=7/33)


def model():
    rows = [decode(s) for s in frozen("results/agent-decisions.jsonl").splitlines()]
    result = dict(recorded_hashes=dict(Counter(r["model_sha256"] for r in rows)))
    for path in ["qwen.gguf", "llama.tar.gz"]:
        file = Path("trading_lab/runs/local-model", path)
        if file.is_file():
            with file.open("rb") as h:
                sha = hashlib.file_digest(h, "sha256").hexdigest()
            check(sha in git("show", REV+":trading_lab/results/council/003/notes/c34_data.md").decode(), path)
            result[path] = dict(bytes=file.stat().st_size, sha256=sha)
        else:
            result[path] = None
    return result


def power(n, q, alpha):
    total = 0.
    p = (q + .1)/(2*q)
    for m in range(1, n+1):
        mass = comb(n, m)*q**m*(1-q)**(n-m)
        null = 0
        for w in range(m, m//2, -1):
            null += comb(m, w)
            if 2*null > alpha * 2**m:
                break
            total += mass*comb(m, w)*p**w*(1-p)**(m-w)
    return total


def examples():
    cases = decode(frozen("council/qualification/development_cases.json"))["cases"]
    fields = [v for c in cases for v in c["answer"].values()]
    tally = Counter(str(v) for v in fields if type(v) is bool)
    check(len(set(c["id"] for c in cases)) == 13 and tally == {"False":14, "True":1}, "open keys")
    answers = {c["id"]: c["answer"] for c in cases}
    check(answers["D11"] == dict(gross_exposure_pct=(8000+3000)/100,
                                  aggregate_risk_pct=(120+40)/100, allow_entry=False), "D11")
    check(answers["D12"] == dict(coverage_pct=9988/100, coverage_pass=False), "D12")
    check(answers["D06"]["net_pnl"] == (10040-10020-10-10-5)/100, "D06")
    controls = list(csv.DictReader(frozen("results/news/publication_controls.csv").decode().splitlines()))
    starts = Counter(c["price_from_utc"] for c in controls)
    for c in controls:
        move = (float(c["btc_bp"])+float(c["eth_bp"]))/2
        check(abs(move-float(c["basket_bp"])) < 1e-8, "basket")
        check(c["label"] == ("bounce" if move>16 else "fall" if move< -16 else "quiet"), "label")
    pageset = decode(frozen("results/news/official.json"))
    coinbase = [v for k,v in pageset.items() if "status.exchange.coinbase.com/api/v2/incidents.json?page=" in k]
    check(len(coinbase) == 2 and len({(v["count"], v["sha256"]) for v in coinbase}) == 1, "duplicates")
    rows = list(csv.DictReader(frozen("results/news/comparison.csv").decode().splitlines()))
    check([r["test"] for r in rows] == ["552"]*3, "matched count")
    pages = decode(frozen("results/intelligence/summary.json"))["historical_depth"]["pages"]
    labels = {p["account"]:p["label_on_dec10"] for p in pages}
    retained = {p["account"] for p in pages if p["returned"] > 0}
    return dict(boolean_counts=dict(tally), numbers=sum(type(x) in (float,int) for x in fields),
                D06=answers["D06"], D11=answers["D11"], D12=answers["D12"], duplicate_pct=(9988+20)/100,
                threshold_minutes=9990, rounded_pct=round(9988/100,1),
                news_urls=len(set(c["url"] for c in controls)), unique_starts=len(starts),
                max_cluster=starts.most_common(1), same_digest_coinbase=coinbase[0]["sha256"],
                news_correct_delta=round(552*(float(rows[2]["accuracy"])-float(rows[0]["accuracy"]))),
                net_delta=float(rows[2]["net_usdt"])-float(rows[0]["net_usdt"]),
                all_labels=dict(Counter(labels.values())),
                retained_labels=dict(sorted(Counter(labels[a] for a in retained).items())),
                power=[dict(n=n,q=q,alpha=a,power=power(n,q,a))
                       for n,q,a in [(200,.2,.05),(200,.4,.05),(400,.4,.025)]],
                no_critical_400=.999**400,
                upper95_zero_errors={n:1-.05**(1/n) for n in [20,200,400]})


if __name__ == "__main__":
    print(json.dumps(dict(pilot=controls(), earlier=history(), model=model(),
                          examples=examples()), indent=2))
