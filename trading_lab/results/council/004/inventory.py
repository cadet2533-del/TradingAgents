"""Read local bare Git history and saved public issue HTML. Never import reviewed repositories."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

def inventory(cache, project, commit, paths):
    name=project.split("/")[-1]
    repo=cache/(name+".git")
    def git(*args):
        return subprocess.check_output(["git","--git-dir",str(repo),*args])
    sha=git("rev-parse",commit+"^{commit}").decode().strip()
    url="https://github.com/"+project
    stamps=[int(x) for x in git("log","--format=%ct",sha).splitlines()]
    history={}
    for s in stamps:
        month=datetime.fromtimestamp(s,timezone.utc).strftime("%Y-%m")
        history[month]=history.get(month,0)+1
    tags=git("tag","--merged",sha,"--sort=-creatordate").decode().splitlines()[:5]
    read=[]
    for path in paths:
        data=git("cat-file","blob",sha+":"+path)
        read.append(dict(path=path,sha256=sha256(data).hexdigest(),url=f"{url}/blob/{sha}/{path}"))
    result=dict(repository=url,revision=sha,commit_url=f"{url}/commit/{sha}",commit_date=git("show","-s","--format=%cI",sha).decode().strip(),
        reachable_commits=len(stamps),committer_months_utc=dict(sorted(history.items())),recent_merged_tags=tags,files=read)
    page=cache/(name+".issues")
    if page.exists():
        blob=page.read_bytes()
        m=re.search(r'<script[^>]+data-target="react-app.embeddedData"[^>]*>(.*?)</script>',blob.decode(),re.S)
        entries=json.loads(m[1])["payload"]["issuesIndexContentRoute"]["results"]
        items=[x["issue"] for x in entries if x.get("issue",{}).get("state")=="REPO_ISSUE_STATE_OPEN"]
        result["issues_first_page"]=dict(url=url+"/issues",sha256=sha256(blob).hexdigest(),
            retrieved_utc=datetime.fromtimestamp(page.stat().st_mtime,timezone.utc).isoformat(),
            open_sample=[{**{k:i[k] for k in ("number","title","updatedAt")},"url":url+"/issues/"+str(i["number"])} for i in items])
    return result

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cache", type=Path)
    cli.add_argument("project")
    cli.add_argument("commit")
    cli.add_argument("paths", nargs="+")
    a=cli.parse_args()
    print(json.dumps(inventory(a.cache,a.project,a.commit,a.paths),ensure_ascii=False,indent=2))
