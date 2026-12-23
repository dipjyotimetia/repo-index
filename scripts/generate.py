"""Render all surfaces from the same validated catalogue and snapshot."""
import html
import json
from common import ROOT,OWNER,load,write,check_catalog

def build():
    projects,taxonomy=check_catalog()
    snapshot=load("catalog/snapshot.json")
    if set(snapshot["repositories"]) != {p["repo"] for p in projects}:
        raise ValueError("Snapshot and curated catalogue differ")
    repairable=set(load("catalog/maintenance.yaml")["repositories"])
    rows=[]
    for p in projects:
        meta=snapshot["repositories"][p["repo"]]
        rows.append({**p,**meta,"maturity":"archived" if meta["archived"] else p["maturity"],
                     "agent_maintenance":p["repo"] in repairable and not meta["archived"],
                     "url":f"https://github.com/{OWNER}/{p['repo']}"})
    rows.sort(key=lambda p:(not p["featured"],p["repo"].lower()))
    lines=["# Open Source Engineering Lab","","A curated index of Dipjyoti Metia's public engineering projects. Independent research and synthetic demos are not production banking systems.","","[Search the catalogue](https://dipjyotimetia.github.io/repo-index/) · [Portfolio](https://dipjyoti.dev/projects/) · [Machine-readable catalogue](docs/catalog.json)","","🤖 marks repositories on the [agent dependency-repair allowlist](docs/maintenance.md).","","## Featured projects",""]
    def entry(p):
        docs=f" · [Docs]({p['docs']})" if p["docs"] else ""
        release=f" · Latest stable release: `{p['latest_release']}`" if p["latest_release"] else " · Stable release not checked" if p["release_status"]=="unknown" else " · No stable GitHub release recorded"
        return f"- [{p['repo']}]({p['url']}) — {p['summary']} **{p['maturity']}**{' · 🤖' if p['agent_maintenance'] else ''}{release}{docs}. Technologies: {', '.join(p['technologies']) or 'not reviewed'}."
    lines.extend(entry(p) for p in rows if p["featured"])
    for group,title in taxonomy.items():
        lines.extend(["",f"## {title}",""])
        lines.extend(entry(p) for p in rows if p["category"]==group)
    lines += ["","## Maintenance","","Curated descriptions are reviewed in Git. The public metadata snapshot is refreshed weekly; a missing stable release does not mean a package is unavailable. Read-only maintenance reports are separate from release or quality claims.","","Claude Code or Codex, on subscription credentials, can draft catalogue entries and propose fixes for failing dependency pull requests in 🤖 repositories. Every result is checked by code, tested without credentials and merged only by a human.","","See [CONTRIBUTING.md](CONTRIBUTING.md) and [maintenance design](docs/maintenance.md).",""]
    readme="\n".join(lines)
    (ROOT/"README.md").write_text(readme,encoding="utf-8")
    write("docs/catalog.json",{"projects":rows,"taxonomy":taxonomy,"unreviewed":snapshot["unreviewed"]})
    (ROOT/"docs/llms.txt").write_text(readme,encoding="utf-8")
    esc=html.escape
    cards=[]
    for p in rows:
        tags="".join(f'<span>{esc(t)}</span>' for t in p["technologies"])
        docs=f'<a href="{esc(p["docs"],quote=True)}">Docs ↗</a>' if p["docs"] else ""
        release=esc(p["latest_release"] or ("Stable release not checked" if p["release_status"]=="unknown" else "No stable GitHub release recorded"))
        search=esc(" ".join([p["repo"],p["summary"],*p["technologies"],taxonomy[p["category"]]]).lower(),quote=True)
        cards.append(f'<article class="card" data-category="{esc(p["category"])}" data-maturity="{esc(p["maturity"])}" data-search="{search}"><div class="eyebrow">{esc(taxonomy[p["category"]])}{" · Featured" if p["featured"] else ""}</div><h2><a href="{esc(p["url"])}">{esc(p["repo"])}</a></h2><p>{esc(p["summary"])}</p><div class="tags">{tags}</div><footer><span>{esc(p["maturity"])}{" · Agent repair allowlisted" if p["agent_maintenance"] else ""} · {release}</span><div><a href="{esc(p["url"])}">Code ↗</a> {docs}</div></footer></article>')
    options="".join(f'<option value="{esc(k)}">{esc(v)}</option>' for k,v in taxonomy.items())
    statuses="".join(f'<option>{esc(x)}</option>' for x in sorted({p["maturity"] for p in rows}))
    (ROOT/"docs/index.html").write_text(f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="Independent open-source engineering projects by Dipjyoti Metia"><title>Open Source Engineering Lab</title><link rel="stylesheet" href="style.css"><script src="filter.js" defer></script></head><body>
<header><nav><a href="https://dipjyoti.dev/">Dipjyoti Metia</a><a href="catalog.json">JSON</a><a href="llms.txt">Agent docs</a><a href="https://github.com/{OWNER}/repo-index">Source</a></nav></header>
<main><section class="hero"><div class="eyebrow">PROJECT CATALOGUE / INDEPENDENT ENGINEERING</div><h1>Open Source<br>Engineering Lab.</h1><p>Explore tools, experiments and reproducible research in agent infrastructure, distributed systems, reliability and developer tooling.</p><div class="stat">{len(rows)} curated projects · {len(taxonomy)} disciplines · {sum(p["featured"] for p in rows)} featured</div></section>
<section class="filters" aria-label="Filter projects"><label>Search<input id="search" type="search" placeholder="Kafka, MCP, testing…"></label><label>Category<select id="category"><option value="">All categories</option>{options}</select></label><label>Maturity<select id="maturity"><option value="">All maturity levels</option>{statuses}</select></label><p id="count" aria-live="polite">{len(rows)} projects</p></section><noscript>All projects are visible. Enable JavaScript for filters.</noscript>
<section class="grid" aria-label="Projects">{''.join(cards)}</section><p id="empty" hidden>No matching projects.</p>
<p class="note">Maturity labels are editorial, not guarantees of support. Releases refer to stable GitHub releases, not package registry availability. Independent synthetic demos do not represent production banking systems.</p></main><footer class="bottom">Source catalogue is versioned in Git · <a href="https://github.com/{OWNER}/repo-index">Contribute a correction</a></footer></body></html>''',encoding="utf-8")

if __name__=="__main__":
    build()
