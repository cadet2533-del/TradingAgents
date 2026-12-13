"""Read JSON blobs and compare advertised lifecycle event sets. Never load a plugin."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).parent
repo, schema = map(Path, sys.argv[1:])
manifest = json.loads((root / "sources/ponytail.json").read_bytes())
host = json.loads((root / "sources/codex.json").read_bytes())["codex-schema"]
raw = schema.read_bytes()
if hashlib.sha256(raw).hexdigest() != host["sha256"]:
    raise ValueError("unexpected host schema")
definitions = json.loads(raw)["definitions"]


def read(path):
    data = subprocess.check_output(["git", "--git-dir", str(repo), "cat-file", "blob",
                                    manifest["revision"] + ":" + path])
    expected = next(row["sha256"] for row in manifest["files"] if row["path"] == path)
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(path)
    return json.loads(data)


hook_path = read(".codex-plugin/plugin.json")["hooks"].removeprefix("./")
hooks = read(hook_path)["hooks"]
matches = [k for k, v in definitions.items() if set(hooks) <= set(v.get("properties", {}))]
print(json.dumps(dict(path=hook_path, events={k: sum(len(m["hooks"]) for m in val)
                                           for k, val in hooks.items()},
                      host_schema=host["revision"], matching_definitions=matches), indent=2))
