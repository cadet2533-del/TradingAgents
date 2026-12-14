"""Extract only repository identity and public flag, never publish session HTML."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import re
import sys

path = Path(sys.argv[1])
raw = path.read_bytes()
fields = dict(re.findall(r'<meta name="octolytics-dimension-repository_(nwo|public)" content="([^"]+)"',
                         raw.decode()))
if fields.get("nwo") != "cadet2533-del/TradingAgents":
    raise ValueError("unverified repository")
print(json.dumps(dict(url="https://github.com/" + fields["nwo"], sha256=sha256(raw).hexdigest(),
                      saved_utc=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                      fields=fields), indent=2))
