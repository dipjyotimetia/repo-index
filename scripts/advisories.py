"""Decide from a lockfile whether a vulnerable dependency version is still installed."""

import json
import re
import tomllib
from pathlib import Path

ORDER = {
    "<": lambda c: c < 0,
    "<=": lambda c: c <= 0,
    ">": lambda c: c > 0,
    ">=": lambda c: c >= 0,
    "=": lambda c: c == 0,
}


def version_key(text):
    """Sortable key for semver, Go and common Python versions. A prerelease sorts before its release."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)(.*)", text.strip().split("+", 1)[0])
    if not match:
        raise ValueError("Unsupported version")
    release = [int(n) for n in match[1].split(".")]
    while release and release[-1] == 0:
        release.pop()
    rest = match[2].lstrip("-.")
    stage = 0 if not rest else 1 if rest.startswith("post") else -1
    return release, stage, [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.findall(r"\d+|[A-Za-z]+", rest)]


def in_range(version, vulnerable):
    """Whether a version matches a GitHub advisory range such as '>= 1.0, < 1.2.3'."""
    for part in vulnerable.split(","):
        match = re.fullmatch(r"(<=|>=|<|>|=)\s*(\S+)", part.strip())
        if not match:
            raise ValueError("Unsupported range")
        left, right = version_key(version), version_key(match[2])
        if not ORDER[match[1]]((left > right) - (left < right)):
            return False
    return True


def go_directives(text):
    """Yield each go.mod directive as a list of words, with blocks flattened."""
    block = ""
    for line in text.splitlines():
        words = line.split("//")[0].replace("(", " ( ").split()
        if not words:
            continue
        if words[-1] == "(":
            block = words[0]
        elif words[0] == ")":
            block = ""
        else:
            yield [block, *words] if block else words


def _go(directory, name):
    text = (directory / "go.mod").read_text(encoding="utf-8")
    return [words[2] for words in go_directives(text) if words[0] == "require" and words[1] == name]


def _npm(directory, name):
    packages = json.loads((directory / "package-lock.json").read_text(encoding="utf-8")).get("packages", {})
    # An aliased install records its real name; links point at workspace folders.
    return [
        meta.get("version", "")
        for path, meta in packages.items()
        if "node_modules/" in path
        and not meta.get("link")
        and meta.get("name", path.rsplit("node_modules/", 1)[1]) == name
    ]


def _bun(directory, name):
    # bun.lock is JSON with trailing commas; every entry starts with "name@version".
    text = (directory / "bun.lock").read_text(encoding="utf-8")
    return [v for v in re.findall(rf'\[\s*"{re.escape(name)}@([^"]+)"', text) if not v.startswith("workspace:")]


def _uv(directory, name):
    normal = lambda n: re.sub(r"[-_.]+", "-", n).lower()
    lock = tomllib.loads((directory / "uv.lock").read_text(encoding="utf-8"))
    return [p.get("version", "") for p in lock.get("package", []) if normal(p["name"]) == normal(name)]


INSTALLED = {"go": _go, "npm": _npm, "bun": _bun, "uv": _uv}


def vulnerable(profile, directory, name, ranges):
    """Whether any installed copy is in range. Anything unreadable counts as vulnerable."""
    for version in INSTALLED[profile](Path(directory), name):
        try:
            if in_range(version, ranges):
                return True
        except ValueError:
            return True
    return False
