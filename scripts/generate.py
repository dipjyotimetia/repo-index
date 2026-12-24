"""Render every page from the validated catalogue and snapshot. The wording lives in templates/."""

import argparse
import html
from string import Template

from common import OWNER, ROOT, check_catalog, load, load_snapshot, run, write

INTRO = (
    "Dipjyoti Metia's maintained open-source projects: AI agents, MCP tooling, load testing and distributed systems."
)
NOTE = "Status is an editorial label, not a promise of support. Releases are stable GitHub releases. The banking system and its data are synthetic."
SITE = f"https://{OWNER}.github.io/repo-index/"
SOURCE = f"https://github.com/{OWNER}/repo-index"
esc = html.escape


def template(name):
    return Template((ROOT / "templates" / name).read_text(encoding="utf-8"))


def render(name, target, **values):
    # substitute() raises on a missing value, so a typo in a template fails the build.
    (ROOT / target).write_text(template(name).substitute(values), encoding="utf-8")


def collect():
    """Return (rows, taxonomy) with metadata merged in, featured projects first."""
    projects, taxonomy = check_catalog()
    snapshot = load_snapshot(projects)
    repairable = set(load("catalog/maintenance.json")["repositories"])
    rows = []
    for p in projects:
        meta = snapshot["repositories"][p["repo"]]
        rows.append(
            {
                **p,
                **meta,
                "maturity": "archived" if meta["archived"] else p["maturity"],
                "agent_maintenance": p["repo"] in repairable and not meta["archived"],
                "url": f"https://github.com/{OWNER}/{p['repo']}",
            }
        )
    return sorted(rows, key=lambda p: (not p["featured"], p["repo"].lower())), taxonomy


def readme_row(p):
    cell = lambda text: text.replace("|", "\\|")
    docs = f"<br>[Docs]({p['docs']})" if p["docs"] else ""
    # Live badge: a new tag shows up without regenerating this file. Untagged repositories read "no tags found".
    tag = f"[![Latest tag of {p['repo']}](https://img.shields.io/github/v/tag/{OWNER}/{p['repo']}?sort=semver&label=&color=1f6f5c)]({p['url']}/tags)"
    return f"| [**{p['repo']}**]({p['url']}){docs} | {cell(p['summary'])} | {cell(', '.join(p['technologies']))} | {p['maturity']} | {tag} |"


def llms_row(p):
    docs = f" Docs: [{p['repo']} docs]({p['docs']})." if p["docs"] else ""
    return f"- [{p['repo']}]({p['url']}): {p['summary']} Built with {', '.join(p['technologies'])}. Status: {p['maturity']}. Release: {p['latest_release'] or 'none yet'}.{docs}"


def card(p, taxonomy):
    title = taxonomy[p["category"]]
    return template("card.html").substitute(
        category=esc(p["category"]),
        category_title=esc(title),
        maturity=esc(p["maturity"]),
        url=esc(p["url"]),
        repo=esc(p["repo"]),
        summary=esc(p["summary"]),
        search=esc(" ".join([p["repo"], p["summary"], *p["technologies"], title]).lower()),
        tags="".join(f"<span>{esc(t)}</span>" for t in p["technologies"]),
        docs=f'<a href="{esc(p["docs"])}">Docs ↗</a>' if p["docs"] else "",
        release=f'<a href="{esc(p["url"])}/releases/latest">{esc(p["latest_release"])}</a>'
        if p["latest_release"]
        else "Release: none yet",
        licence=esc(p["license"] if p["license"] not in {None, "NOASSERTION"} else "No licence detected"),
    )


def build():
    rows, taxonomy = collect()

    def sections(before, row):
        return "\n".join(
            "\n".join([f"## {title}", "", *before, *(row(p) for p in rows if p["category"] == key), ""])
            for key, title in taxonomy.items()
        )

    table = ["| Project | What it does | Built with | Status | Latest tag |", "| --- | --- | --- | --- | --- |"]
    render("README.md", "README.md", intro=INTRO, site=SITE, tables=sections(table, readme_row))
    render(
        "llms.txt", "docs/llms.txt", intro=INTRO, note=NOTE, site=SITE, source=SOURCE, projects=sections([], llms_row)
    )
    render(
        "index.html",
        "docs/index.html",
        intro=esc(INTRO),
        note=esc(NOTE),
        site=SITE,
        source=SOURCE,
        count=len(rows),
        released=sum(bool(p["latest_release"]) for p in rows),
        cards="".join(card(p, taxonomy) for p in rows),
        categories="".join(f'<option value="{esc(k)}">{esc(v)}</option>' for k, v in taxonomy.items()),
        statuses="".join(f"<option>{esc(x)}</option>" for x in sorted({p["maturity"] for p in rows})),
    )
    write("docs/catalog.json", {"projects": rows, "taxonomy": taxonomy})


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    build()


if __name__ == "__main__":
    run(main)
