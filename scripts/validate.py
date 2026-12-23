"""Run offline validation, validate links against the public metadata snapshot."""
from common import ROOT, check_catalog, load, OWNER
import re

def main():
    projects,taxonomy=check_catalog()
    snapshot=load("catalog/snapshot.json")
    if set(snapshot["repositories"])!={p["repo"] for p in projects}:
        raise ValueError("Incomplete metadata snapshot")
    for n,meta in snapshot["repositories"].items():
        if set(meta)!={"repo_id","language","topics","license","archived","latest_release","release_status"} or not re.fullmatch(r"\d+",meta["repo_id"]):
            raise ValueError(f"Invalid public metadata: {n}")
        if meta["release_status"] not in {"available","none","unknown"} or (meta["release_status"]=="available")!=bool(meta["latest_release"]):
            raise ValueError(f"Invalid release evidence: {n}")
    for p in projects:
        if p["featured"] and p["maturity"]=="unreviewed":
            raise ValueError("Unreviewed entry cannot be featured")
    print(f"Valid catalogue: {len(projects)} projects, {len(taxonomy)} categories")
if __name__=="__main__":
    main()
