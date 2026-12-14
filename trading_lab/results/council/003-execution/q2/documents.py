"""Read a fixed set of public text files from the GitHub documentation repo only."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

REVISION = "9fb65586695730468eb620cc391d312f00094793"
PATHS = {
    "hardware": "data/reusables/actions/supported-github-runners.md",
    "terms": "site-policy/github-terms/github-terms-for-additional-products-and-features.md",
    "trade": "site-policy/other-site-policies/github-and-trade-controls.md",
    "billing": "billing/concepts/product-billing/github-actions.md",
    "limits": "actions/reference/limits.md",
    "runners": "actions/reference/runners/github-hosted-runners.md",
    "vm": "actions/how-tos/manage-runners/github-hosted-runners/use-github-hosted-runners.md",
}


def main(directory):
    result = json.loads(Path(sys.argv[2]).read_bytes()) if len(sys.argv)>2 else {}
    for key, path in PATHS.items():
        path = path if path.startswith("data/") else "content/" + path
        url = f"https://raw.githubusercontent.com/github/docs/{REVISION}/{path}"
        target = directory / (key + ".md")
        if (result.get(key, {}).get("url") == url and target.is_file()
                and sha256(target.read_bytes()).hexdigest() == result[key].get("sha256")):
            continue
        response = subprocess.run(["curl", "-q", "-sS", "--max-time", "15",
                                   "-w", "%{http_code}", "-o", str(target), url],
                                  capture_output=True, text=True)
        status = response.stdout
        item = {"url": url, "http": status, "exit": response.returncode,
                "utc": datetime.now(timezone.utc).isoformat()}
        if response.returncode == 0 and status == "200":
            item["sha256"] = sha256(target.read_bytes()).hexdigest()
        result[key] = item
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
