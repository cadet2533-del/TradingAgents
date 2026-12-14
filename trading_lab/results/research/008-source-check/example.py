"""Read only pinned local inputs. Emit a deterministic bundle for review."""
import json
from pathlib import Path
from events import encode, normalize, transcript
from timeline import snapshot

HERE = Path(__file__).resolve().parent
ISSUE = "SIM-2025-001"


def fixtures():
    return json.loads((HERE / "examples.json").read_bytes())


def build():
    note = transcript((HERE.parent / "chatgpt-007-global-intelligence.md").read_bytes())
    inputs = fixtures()
    records = [normalize(item["document"].encode("utf-8"), item["receipt"])
               for item in inputs["examples"]]
    result = {"local_reference": note, "synthetic_audit": records, "slices": []}
    for cutoff in inputs["as_of"]:
        view = snapshot(records + [note], ISSUE, cutoff)
        # Compact projection, keys resolve within this family to entries of the audit.
        view["active"] = sorted(view["active"])
        result["slices"].append(view)
    return result


if __name__ == "__main__":
    print(encode(build()).decode("utf-8"))
