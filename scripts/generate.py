"""Render all surfaces from the same validated catalogue and snapshot."""
import html
import json
from common import ROOT,OWNER,load,write,check_catalog

RELEASE={"unknown":"not checked","none":"none yet"}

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
    site=f"https://{OWNER}.github.io/repo-index/"
    source=f"https://github.com/{OWNER}/repo-index"
    intro="Dipjyoti Metia's maintained open-source projects: AI agents, MCP tooling, load testing and distributed systems."
    note="Status is an editorial label, not a promise of support. Releases are stable GitHub releases. The banking system and its data are synthetic."
    groups=[(title,[p for p in rows if p["category"]==key]) for key,title in taxonomy.items()]
    cell=lambda text:text.replace("|","\\|")
    lines=["# Open Source Engineering Lab","",intro,"",f"**[Browse the catalogue]({site})** · [Portfolio](https://dipjyoti.dev/) · [JSON](docs/catalog.json) · [llms.txt](docs/llms.txt)",""]
    for title,members in groups:
        lines+=[f"## {title}","","| Project | What it does | Built with | Status | Latest tag |","| --- | --- | --- | --- | --- |"]
        for p in members:
            docs=f"<br>[Docs]({p['docs']})" if p["docs"] else ""
            # Live badge: a new tag shows up without regenerating this file. Untagged repositories read "no tags found".
            tag=f"[![Latest tag of {p['repo']}](https://img.shields.io/github/v/tag/{OWNER}/{p['repo']}?sort=semver&label=&color=1f6f5c)]({p['url']}/tags)"
            lines.append(f"| [**{p['repo']}**]({p['url']}){docs} | {cell(p['summary'])} | {cell(', '.join(p['technologies']))} | {p['maturity']} | {tag} |")
        lines.append("")
    lines+=["Status is an editorial label, not a promise of support. Tag badges are read live from each repository. The banking system and its data are synthetic.","","## How it is maintained","",
        "![Animated diagrams of three flows. One: the hand-picked catalogue is refreshed weekly with public GitHub data, you merge the pull request, and the README and website update. Two: a failed dependency update goes through plan, propose, verify and publish, and you merge the fix. Three: a security alert goes through the same four jobs and ends in a new pull request that you merge. A rejected fix or a failing test stops the flow and nothing is pushed.](docs/assets/architecture.gif)","",
        "- **Dependencies:** Renovate opens the update pull requests, using the [shared preset](default.json) in this repository.",
        "- **Repairs:** when an update fails its checks, Claude Code or Codex can propose a fix, using a subscription instead of a metered API key. This is off until a credential is added. Code checks every patch, tests run without credentials, and only a person merges.",
        "- **Security alerts:** Dependabot and code scanning alerts in these repositories can be fixed the same way, as pull requests for review. This is also off by default.",
        "- **This page:** the README and the site are generated from [`catalog/projects.yaml`](catalog/projects.yaml). Tag badges in the README are live; release and licence data on the site is refreshed weekly through a pull request.","",
        "See the [maintenance guide](docs/maintenance.md) and [CONTRIBUTING.md](CONTRIBUTING.md).",""]
    (ROOT/"README.md").write_text("\n".join(lines),encoding="utf-8")
    write("docs/catalog.json",{"projects":rows,"taxonomy":taxonomy})
    text=["# Open Source Engineering Lab","",f"> {intro}","",note,""]
    for title,members in groups:
        text+=[f"## {title}",""]
        for p in members:
            docs=f" Docs: [{p['repo']} docs]({p['docs']})." if p["docs"] else ""
            text.append(f"- [{p['repo']}]({p['url']}): {p['summary']} Built with {', '.join(p['technologies'])}. Status: {p['maturity']}. Release: {p['latest_release'] or RELEASE[p['release_status']]}.{docs}")
        text.append("")
    text+=["## Optional","",f"- [Catalogue as JSON]({site}catalog.json)",f"- [Source and maintenance guide]({source})",""]
    (ROOT/"docs/llms.txt").write_text("\n".join(text),encoding="utf-8")
    esc=html.escape
    cards=[]
    for p in rows:
        tags="".join(f'<span>{esc(t)}</span>' for t in p["technologies"])
        docs=f'<a href="{esc(p["docs"],quote=True)}">Docs ↗</a>' if p["docs"] else ""
        release=f'<a href="{esc(p["url"],quote=True)}/releases/latest">{esc(p["latest_release"])}</a>' if p["latest_release"] else f'Release: {RELEASE[p["release_status"]]}'
        search=esc(" ".join([p["repo"],p["summary"],*p["technologies"],taxonomy[p["category"]]]).lower(),quote=True)
        cards.append(f'<article class="card" data-category="{esc(p["category"])}" data-maturity="{esc(p["maturity"])}" data-search="{search}"><div class="eyebrow">{esc(taxonomy[p["category"]])}</div><h2><a href="{esc(p["url"])}">{esc(p["repo"])}</a></h2><p>{esc(p["summary"])}</p><div class="tags">{tags}</div><footer><span>{esc(p["maturity"])} · {release}</span><div><a href="{esc(p["url"])}">Code ↗</a> {docs}</div></footer></article>')
    options="".join(f'<option value="{esc(k)}">{esc(v)}</option>' for k,v in taxonomy.items())
    statuses="".join(f'<option>{esc(x)}</option>' for x in sorted({p["maturity"] for p in rows}))
    (ROOT/"docs/index.html").write_text(f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="{esc(intro,quote=True)}"><link rel="canonical" href="{site}"><meta property="og:title" content="Open Source Engineering Lab"><meta property="og:description" content="{esc(intro,quote=True)}"><meta property="og:url" content="{site}"><meta property="og:type" content="website"><title>Open Source Engineering Lab</title><link rel="stylesheet" href="style.css"><script src="filter.js" defer></script></head><body>
<header><nav><a href="https://dipjyoti.dev/">Dipjyoti Metia</a><a href="catalog.json">JSON</a><a href="llms.txt">llms.txt</a><a href="https://github.com/{OWNER}/repo-index">Source</a></nav></header>
<main><section class="hero"><h1>Open Source<br>Engineering Lab.</h1><p>{esc(intro)}</p><div class="stat">{len(rows)} projects · {sum(bool(p["latest_release"]) for p in rows)} with a stable release</div></section>
<section class="filters" aria-label="Filter projects"><label>Search<input id="search" type="search" placeholder="Kafka, MCP, Go…"></label><label>Category<select id="category"><option value="">All categories</option>{options}</select></label><label>Status<select id="maturity"><option value="">Any status</option>{statuses}</select></label><p id="count" aria-live="polite">{len(rows)} projects</p></section><noscript>All projects are visible. Enable JavaScript for filters.</noscript>
<section class="grid" aria-label="Projects">{''.join(cards)}</section><p id="empty" hidden>No matching projects.</p>
<p class="note">{esc(note)}</p></main><footer class="bottom">Generated from the <a href="{source}">source catalogue</a></footer></body></html>''',encoding="utf-8")

if __name__=="__main__":
    build()
