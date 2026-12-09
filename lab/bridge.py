"""Explicit local-only TradingAgents bridge. No paid provider fallback."""
import json, os, subprocess, re
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse
def main():
    root=Path(__file__).parent
    target=root/"user_data"/"approval.json"
    target.unlink(missing_ok=True)
    env={k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ("API_KEY","TOKEN","SECRET"))}
    env["HOME"]=str(root/".agent-home")
    env["TRADINGAGENTS_BASE_URL"]="http://127.0.0.1:11434/v1"
    env["TRADINGAGENTS_MODEL"]="openai-compatible/qwen2.5:3b"
    pairs={}
    for pair in ("BTC/USDT","ETH/USDT"):
        prompt=f"Risk review {pair}. If you lack verified recent market data answer BLOCK. Otherwise answer only ALLOW or BLOCK on its own line. No trade execution."
        try:
            p=subprocess.run(["tradingagents","--model",env["TRADINGAGENTS_MODEL"],"-p",prompt],env=env,capture_output=True,text=True,timeout=120)
            pairs[pair]="ALLOW" if p.returncode==0 and p.stdout.strip()=="ALLOW" else "BLOCK"
        except (OSError,subprocess.TimeoutExpired):
            pairs[pair]="BLOCK"
    tmp=target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"as_of":datetime.now(timezone.utc).isoformat(),"pairs":pairs}))
    tmp.replace(target)
if __name__=="__main__": main()
