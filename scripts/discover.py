"""Collect allowlisted public metadata; abort without writing on incomplete discovery."""
import argparse
from common import api,paginate,public_repo,project_index,check_catalog,write,load,OWNER

def renamed(missing, eligible, previous):
    """Match missing names to current ones by immutable repository id."""
    names={str(r["id"]):name for name,r in eligible.items()}
    ids={n:(previous.get(n) or {}).get("repo_id") for n in missing}
    return {n:names[i] for n,i in ids.items() if i in names}

def collect(repos, release_lookup, previous=None):
    curated=project_index()
    eligible={r["name"]:r for r in repos if public_repo(r)}
    missing=set(curated)-set(eligible)
    if missing:
        moves=renamed(missing,eligible,previous or {})
        detail=", ".join(f"{n} (renamed to {moves[n]})" if n in moves else n for n in sorted(missing))
        raise ValueError("Curated repositories missing from public inventory; review before publishing: "+detail)
    snapshot={}
    for name in sorted(curated):
        r=eligible[name]
        release=release_lookup(name)
        snapshot[name]={"repo_id":str(r["id"]), "language":r.get("language"),"topics":sorted(r.get("topics",[])),
            "license":(r.get("license") or {}).get("spdx_id"),"archived":bool(r.get("archived")),
            "latest_release":release["tag_name"] if release else None,"release_status":"available" if release else "none"}
    return {"repositories":snapshot,"unreviewed":sorted(set(eligible)-set(curated))}

def main():
    check_catalog()
    snapshot=collect(paginate(f"users/{OWNER}/repos",{"type":"owner"}),
                     lambda name:api(f"repos/{OWNER}/{name}/releases/latest",missing_ok=True),
                     load("catalog/snapshot.json")["repositories"])
    write("catalog/snapshot.json",snapshot)
    print(f"Collected {len(snapshot['repositories'])} curated public repositories; {len(snapshot['unreviewed'])} need review")

if __name__=="__main__":
    main()
