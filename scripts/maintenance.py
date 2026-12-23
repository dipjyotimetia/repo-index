"""Read-only PR status report; never dumps logs or executes PR code."""
import json
from common import OWNER, api, paginate, load, public_repo, check_catalog

def classify(repo, pr, checks, statuses):
    sha=pr["head"]["sha"]
    relevant=[c for c in checks if c.get("head_sha")==sha]
    latest={}
    for c in sorted(relevant,key=lambda x:x.get("id",0)):
        latest[(c.get("app",{}).get("id"),c.get("name"))]=c
    checks=list(latest.values())
    failed=any(c.get("conclusion") in {"failure","timed_out","action_required","startup_failure"} for c in checks)
    failed |= statuses.get("state") in {"failure","error"}
    pending=any(c.get("status")!="completed" for c in checks) or statuses.get("state")=="pending"
    # A green subset cannot establish all required branch checks.
    state="failure-observed" if failed else "pending-or-unknown" if pending or not checks else "no-failure-observed"
    return {"repo":repo,"pr":pr["number"],"head":sha,"state":state}

def main():
    check_catalog()
    policy=load("catalog/maintenance.yaml")
    result=[]
    errors=[]
    for name in policy["repositories"]:
        path=f"repos/{OWNER}/{name}"
        try:
            if not public_repo(api(path)):
                raise ValueError("Not a public owned non-fork repository")
            for pr in paginate(path+"/pulls",{"state":"open"}):
                if pr.get("user",{}).get("login") not in policy["bot_accounts"]:
                    continue
                if pr.get("draft") or (pr.get("head",{}).get("repo") or {}).get("full_name")!=f"{OWNER}/{name}":
                    continue
                sha=pr["head"]["sha"]
                # GitHub check-runs uses an envelope; paginate manually.
                checks=[]
                page=1
                while True:
                    batch=api(path+f"/commits/{sha}/check-runs",{"per_page":100,"page":page})["check_runs"]
                    checks.extend(batch)
                    if len(batch)<100: break
                    page+=1
                statuses=api(path+f"/commits/{sha}/status")
                # Re-read before reporting to prevent stale-head attribution.
                live=api(path+f"/pulls/{pr['number']}")
                if live["state"]!="open" or live["head"]["sha"]!=sha:
                    result.append({"repo":name,"pr":pr["number"],"head":sha,"state":"stale"})
                else:
                    result.append(classify(name,pr,checks,statuses))
        except (RuntimeError,ValueError,KeyError,OSError) as error:
            errors.append({"repo":name,"state":"unknown","reason":type(error).__name__})
    print(json.dumps({"results":result,"errors":errors},indent=2))
    return 1 if errors else 0

if __name__=="__main__":
    raise SystemExit(main())
