"""Draft catalogue entries with an agent; accept only what the repository's own text supports.

propose   public reads + subscription credential   write proposals.json
apply     no credentials                           merge valid proposals into the catalogue
"""
import argparse
import base64
import json
import re
import tempfile
from pathlib import Path
from urllib.parse import urlparse
import agent
from common import OWNER, ROOT, api, check_catalog, load, public_repo

PROPOSABLE_MATURITY = ["active", "earlier", "experimental", "research", "specification"]
MAX_PER_RUN = 5

def schema(taxonomy):
    text = {"type": "string"}
    properties = {"summary": text, "category": {"type": "string", "enum": [k for k in taxonomy if k != "experiments"]},
                  "maturity": {"type": "string", "enum": PROPOSABLE_MATURITY},
                  "technologies": {"type": "array", "items": text}, "docs": text,
                  "evidence": {"type": "array", "items": text},
                  "confidence": {"type": "string", "enum": ["low", "medium", "high"]}}
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}

def candidates(projects, snapshot, requested=()):
    """Requested names, otherwise entries nobody has reviewed plus newly discovered repositories."""
    known = [p["repo"] for p in projects] + snapshot["unreviewed"]
    if unknown := set(requested) - set(known):
        raise ValueError("Not a public catalogue candidate: " + ", ".join(sorted(unknown)))
    pending = [p["repo"] for p in projects if p["maturity"] == "unreviewed"] + snapshot["unreviewed"]
    return list(dict.fromkeys(requested or pending))[:MAX_PER_RUN]

def collect(name):
    path = f"repos/{OWNER}/{name}"
    repo = api(path)
    if not public_repo(repo):
        raise ValueError(f"Not a public owned non-fork repository: {name}")
    readme = api(path + "/readme", missing_ok=True)
    listing = api(path + "/contents/", missing_ok=True) or []
    return {"name": name, "description": repo.get("description") or "", "homepage": repo.get("homepage") or "",
            "topics": repo.get("topics", []), "languages": list(api(path + "/languages")),
            "files": [f["name"] for f in listing][:80],
            "readme": base64.b64decode(readme["content"]).decode("utf-8", "replace")[:30_000] if readme else ""}

def squash(text):
    return re.sub(r"\s+", " ", text).strip().lower()

def ground(proposal, data):
    """Turn a model answer into an entry, or raise ValueError saying what is unsupported."""
    if proposal["confidence"] == "low":
        raise ValueError("the repository does not say enough about itself")
    readme = squash(data["readme"])
    quotes = [squash(q) for q in proposal["evidence"]]
    if not quotes or any(len(q) < 12 or q not in readme for q in quotes):
        raise ValueError("a supporting quote is not in the README")
    summary = proposal["summary"].strip()
    if not 20 <= len(summary) <= 160 or summary != agent.plain(summary, 160):
        raise ValueError("the summary is not one plain sentence")
    corpus = squash(json.dumps(data, ensure_ascii=False))
    named = lambda t: re.search(rf"(?<![a-z0-9]){re.escape(squash(t))}(?![a-z0-9])", corpus)
    technologies = [t.strip() for t in proposal["technologies"] if t.strip() and t == agent.plain(t, 40) and named(t)][:8]
    docs = proposal["docs"].strip() or None
    if docs:
        url = urlparse(docs)
        listed = {u.rstrip("/.,)") for u in re.findall(r"https://[^\s\"'<>\])]+", data["readme"] + " " + data["homepage"])}
        if url.scheme != "https" or not url.hostname or docs.rstrip("/") not in listed:
            docs = None
    return {"repo": data["name"], "category": proposal["category"], "maturity": proposal["maturity"],
            "summary": summary, "technologies": technologies, "docs": docs}

def propose(names, taxonomy):
    accepted, skipped, broken = [], [], []
    with tempfile.TemporaryDirectory() as empty:
        for name in names:
            data = collect(name)
            question = prompt() + "\n\n" + agent.untrusted("repository", json.dumps(data, indent=1, ensure_ascii=False))
            try:
                provider, answer = agent.run(question, schema(taxonomy), empty)
                accepted.append(ground(answer, data))
                print(f"{name}: drafted by {provider}")
            except ValueError as error:
                skipped.append({"repo": name, "reason": str(error)})
                print(f"{name}: skipped, {error}")
            except agent.AgentError as error:
                broken.append(f"{name}: {error}")
    if broken and not accepted:
        raise agent.AgentError("; ".join(broken))
    skipped += [{"repo": b.split(":", 1)[0], "reason": "no agent answer"} for b in broken]
    return {"accepted": accepted, "skipped": skipped}

def prompt():
    return (ROOT / "prompts/curate.md").read_text(encoding="utf-8")

def merge(projects, accepted):
    """Update entries in place; `featured` always stays a human decision."""
    entries = {p["repo"]: dict(p) for p in projects}
    for entry in accepted:
        current = entries.get(entry["repo"], {"featured": False})
        entries[entry["repo"]] = {k: {**current, **entry}[k] for k in ("repo", "category", "maturity", "featured", "summary", "technologies", "docs")}
    return list(entries.values())

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=["propose", "apply"])
    parser.add_argument("--file", type=Path, default=Path("proposals.json"))
    parser.add_argument("--repos", default="", help="space-separated names to re-review")
    options = parser.parse_args()
    projects, taxonomy = check_catalog()
    if options.stage == "propose":
        names = candidates(projects, load("catalog/snapshot.json"), options.repos.split())
        options.file.write_text(json.dumps(propose(names, taxonomy), indent=2, ensure_ascii=False), encoding="utf-8")
        return
    accepted = json.loads(options.file.read_text(encoding="utf-8"))["accepted"]
    (ROOT / "catalog/projects.yaml").write_text(json.dumps(merge(projects, accepted), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    check_catalog()
    print(f"Applied {len(accepted)} proposals")

if __name__ == "__main__":
    main()
