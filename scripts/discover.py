"""Refresh public metadata for the catalogued repositories only; abort without writing if one is unavailable."""

import argparse

from common import OWNER, CatalogError, api, check_catalog, load, project_index, public_repo, run, summary, table, write


def collect(repo_lookup, release_lookup):
    snapshot = {}
    for name in sorted(project_index()):
        r = repo_lookup(name)
        if not r or not public_repo(r) or r["name"] != name:
            raise CatalogError(
                f"Catalogued repository is renamed, deleted or not public; review before publishing: {name}"
            )
        release = release_lookup(name)
        snapshot[name] = {
            "repo_id": str(r["id"]),
            "language": r.get("language"),
            "topics": sorted(r.get("topics", [])),
            "license": (r.get("license") or {}).get("spdx_id"),
            "archived": bool(r.get("archived")),
            "latest_release": release["tag_name"] if release else None,
            "release_status": "available" if release else "none",
        }
    return {"repositories": snapshot}


def changes(before, after):
    """Rows of (repository, field, old, new)."""
    show = lambda value: ", ".join(value) if isinstance(value, list) else "none" if value is None else str(value)
    rows = []
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if old is None or new is None:
            rows.append((name, "listed", "no" if old is None else "yes", "no" if new is None else "yes"))
            continue
        rows += [
            (name, field, show(old.get(field)) or "none", show(new[field]) or "none")
            for field in sorted(new)
            if old.get(field) != new[field] and field != "release_status"
        ]
    return rows


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    check_catalog()
    snapshot = collect(
        lambda name: api(f"repos/{OWNER}/{name}", missing_ok=True),
        lambda name: api(f"repos/{OWNER}/{name}/releases/latest", missing_ok=True),
    )
    changed = changes(load("catalog/snapshot.json")["repositories"], snapshot["repositories"])
    write("catalog/snapshot.json", snapshot)
    summary(
        "## Public metadata\n\n"
        + (table(["Repository", "Field", "Before", "Now"], changed) if changed else "No change.\n\n")
    )
    print(f"Collected {len(snapshot['repositories'])} public repositories")


if __name__ == "__main__":
    run(main)
