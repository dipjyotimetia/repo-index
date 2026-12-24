"""Check the catalogue and its public metadata snapshot. Works offline."""

import argparse
import re

from common import CatalogError, check_catalog, load_snapshot, run

FIELDS = {"repo_id", "language", "topics", "license", "archived", "latest_release", "release_status"}


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    projects, taxonomy = check_catalog()
    for n, meta in load_snapshot(projects)["repositories"].items():
        if set(meta) != FIELDS or not re.fullmatch(r"\d+", meta["repo_id"]):
            raise CatalogError(f"catalog/snapshot.json, {n}: unexpected fields; run python scripts/discover.py")
        if meta["release_status"] not in {"available", "none"} or (meta["release_status"] == "available") != bool(
            meta["latest_release"]
        ):
            raise CatalogError(f"catalog/snapshot.json, {n}: release fields disagree; run python scripts/discover.py")
    print(f"Valid catalogue: {len(projects)} projects, {len(taxonomy)} categories")


if __name__ == "__main__":
    run(main)
