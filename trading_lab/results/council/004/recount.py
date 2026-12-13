"""Recompute paired medians summaries from the pinned Markdown table, no third-party imports."""
import hashlib
import json
from pathlib import Path
import statistics
import sys

info = json.loads((Path(__file__).parent / "sources/ponytail.json").read_text())
raw = Path(sys.argv[1]).read_bytes()
expected = next(f["sha256"] for f in info["files"] if f["path"].endswith("2026-10-07-agentic.md"))
if hashlib.sha256(raw).hexdigest() != expected:
    raise ValueError("unrecognized table")
rows = []
for line in raw.decode().split("## Per task\n")[1].splitlines():
    if line.startswith("| `"):
        name, kind, loc, cost, checks = (s.strip() for s in line.strip("|").split("|"))
        rates = None if checks == "n/a" else [int(c.split("/")[0]) for c in checks.split(" / ")]
        rows.append((name.strip("`"), kind, list(map(int, loc.split(" / "))),
                     [None if x == "timeout" else float(x) for x in cost.split(" / ")], rates))
if len(rows) != len(set(r[0] for r in rows)) or len(rows) != 39:
    raise ValueError("unexpected task set")
out = {"source_sha256": expected, "n": len(rows),
       "passed_none_pt4_pt5": [sum(r[4][i] for r in rows if r[4]) for i in range(3)],
       "checks_per_arm": 5 * sum(r[4] is not None for r in rows)}
for kind in ["all", *sorted(set(r[1] for r in rows))]:
    group = [r for r in rows if kind in ("all", r[1])]
    stats = out[kind] = {"n": len(group)}
    for j,key in [(2,"loc"),(3,"cost")]:
        pairs = [(r[j][0],r[j][2]) for r in group if r[j][0] and r[j][2]]
        stats[key] = {"excluded": [r[0] for r in group if not (r[j][0] and r[j][2])],
                      "pairs": len(pairs), "lower": sum(a > b for a,b in pairs),
                      "higher": sum(a < b for a,b in pairs),
                      "geomean_delta_pct":round(100*(statistics.geometric_mean(b/a for a,b in pairs)-1),3)}
print(json.dumps(out,indent=2))
