"""Refresh public metadata for the catalogued repositories only; abort without writing if one is unavailable."""
from common import OWNER,api,public_repo,project_index,check_catalog,write

def collect(repo_lookup, release_lookup):
    snapshot={}
    for name in sorted(project_index()):
        r=repo_lookup(name)
        if not r or not public_repo(r) or r["name"]!=name:
            raise ValueError(f"Catalogued repository is renamed, deleted or not public; review before publishing: {name}")
        release=release_lookup(name)
        snapshot[name]={"repo_id":str(r["id"]), "language":r.get("language"),"topics":sorted(r.get("topics",[])),
            "license":(r.get("license") or {}).get("spdx_id"),"archived":bool(r.get("archived")),
            "latest_release":release["tag_name"] if release else None,"release_status":"available" if release else "none"}
    return {"repositories":snapshot}

def main():
    check_catalog()
    snapshot=collect(lambda name:api(f"repos/{OWNER}/{name}",missing_ok=True),
                     lambda name:api(f"repos/{OWNER}/{name}/releases/latest",missing_ok=True))
    write("catalog/snapshot.json",snapshot)
    print(f"Collected {len(snapshot['repositories'])} public repositories")

if __name__=="__main__":
    main()
