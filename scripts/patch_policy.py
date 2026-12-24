"""Isolated target checkout and the deterministic rules every agent patch must pass."""
import fnmatch
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from common import OWNER

def bun_script(name):
    # Without the check, a missing script falls through to a program on PATH such as /usr/bin/test.
    return f"if jq -e '.scripts.{name}' package.json >/dev/null; then bun run {name}; fi"

# Built-in recipe per ecosystem. `normalize` refreshes lockfiles; `verify` proves the build.
PROFILES = {
    "go": {"manifest": "go.mod", "files": {"go.mod", "go.sum"},
           "normalize": ["go mod tidy"], "verify": ["go build ./...", "go vet ./...", "go test ./..."]},
    "npm": {"manifest": "package-lock.json", "files": {"package.json", "package-lock.json"},
            "normalize": ["npm install --package-lock-only --ignore-scripts --no-audit --no-fund"],
            "verify": ["npm ci --no-audit --no-fund", "npm run build --if-present", "npm test --if-present"]},
    "uv": {"manifest": "uv.lock", "files": {"pyproject.toml", "uv.lock"},
           "normalize": ["uv lock"], "verify": ["uv sync --frozen", "uv run --frozen python -m pytest"]},
    "bun": {"manifest": "bun.lock", "files": {"package.json", "bun.lock"},
            "normalize": ["bun install --lockfile-only --ignore-scripts"],
            "verify": ["bun install --frozen-lockfile", bun_script("typecheck"), bun_script("build"), bun_script("test")]},
    # Compile only: service integration tests stay in the target repository's own CI.
    "gradle": {"manifest": "gradlew", "files": {"build.gradle.kts", "build.gradle", "libs.versions.toml", "gradle.properties", "settings.gradle.kts"},
               "normalize": [], "verify": ["./gradlew --no-daemon testClasses"]},
}
MANIFESTS = {"go.mod", "package.json", "pyproject.toml", "build.gradle.kts", "build.gradle", "libs.versions.toml", "gradle.properties"}
GENERATED = {"go.sum", "package-lock.json", "bun.lock", "uv.lock"}
# Changing these could alter CI, agent instructions, ownership or package sources.
DENIED = (".github/*", ".git*", "*/.git*", ".claude/*", "*/.claude/*", ".codex/*", "*/.codex/*", ".agents/*", ".cursor/*",
          "CLAUDE.md", "*/CLAUDE.md", "AGENTS.md", "*/AGENTS.md", "REVIEW.md", "CODEOWNERS", "*/CODEOWNERS",
          ".npmrc", "*/.npmrc", "bunfig.toml", "*/bunfig.toml", ".env*", "*/.env*", "gradle/wrapper/*", "*/gradle/wrapper/*", ".gitlab-ci.yml", ".circleci/*",
          # Scanner configuration: editing it would hide a finding instead of fixing it.
          ".trivyignore*", "*/.trivyignore*", ".semgrepignore", ".snyk", "*/.snyk", "osv-scanner.toml", "*/osv-scanner.toml", ".golangci.*", "*/.golangci.*")
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|e2e)/|_test\.go$|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)test_[^/]*\.py$|(Test|Tests|IT)\.(java|kt)$")
SKIP_MARKER = re.compile(r"\bt\.Skip(f|Now)?\(|\b(it|test|describe)\.(skip|todo|only)\b|\bx(it|describe)\(|@(Disabled|Ignore)\b|pytest\.(mark\.)?(skip|xfail)|unittest\.skip|//nolint|eslint-disable|@ts-(ignore|nocheck|expect-error)|noqa|codeql\[|lgtm\s*\[|#\s*nosec|nosemgrep|NOSONAR|trivy:ignore|@SuppressWarnings")

JS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
SOURCES = {"go": (".go",), "npm": JS, "bun": JS, "uv": (".py",)}

class PolicyViolation(ValueError):
    """The patch breaks a rule; the message is safe to publish."""

class Tree:
    """A checkout whose Git metadata lives outside the directory an agent may edit."""
    def __init__(self, root):
        root = Path(root).resolve()
        self.src = root / "src"
        self.gitdir = root / "meta.git"

    def git(self, *args, data=None):
        env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_TERMINAL_PROMPT": "0", "GIT_LITERAL_PATHSPECS": "1", "GIT_LFS_SKIP_SMUDGE": "1"}
        env.update({k: v for k, v in os.environ.items() if k.lower() in {"https_proxy", "http_proxy", "no_proxy", "ssl_cert_file", "git_ssl_cainfo"}})
        done = subprocess.run(["git", "--git-dir", str(self.gitdir), "--work-tree", str(self.src),
                               "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", *args],
                              input=data, capture_output=True, env=env, cwd=self.src)
        if done.returncode:
            raise RuntimeError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace')[-300:].strip()}")
        return done.stdout

    def checkout(self, repo, head, base=None, url=None):
        self.src.mkdir(parents=True)
        self.git("init", "-q")
        url = url or f"https://github.com/{OWNER}/{repo}.git"
        self.git("fetch", "-q", "--depth", "1", "--no-tags", url, *filter(None, [head, base]))
        self.git("checkout", "-q", "--detach", head)
        return self

    def reset(self):
        self.git("reset", "-q", "--hard", "HEAD")
        self.git("clean", "-qffdx")

    def stage(self):
        self.git("add", "-A")

    def patch(self):
        self.stage()
        return self.git("diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames", "HEAD")

    def apply(self, patch):
        if patch.strip():
            self.git("apply", "--index", "--whitespace=nowarn", "-", data=patch)

    def changes(self):
        """Staged changes as (status, old mode, new mode, path)."""
        fields = self.git("diff", "--cached", "--raw", "-z", "--no-renames", "HEAD").decode("utf-8", "surrogateescape").split("\0")
        rows = []
        for meta, path in zip(fields[0::2], fields[1::2]):
            old, new, _, _, status = meta.lstrip(":").split()
            rows.append((status, old, new, path))
        return rows

    def blob(self, rev, path):
        try:
            return self.git("cat-file", "blob", f"{rev}:{path}")
        except RuntimeError:
            return None

def denied(path):
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in DENIED)

def inspect(tree, limits, base=None):
    """Raise PolicyViolation unless every staged change is acceptable; return changed paths."""
    tree.stage()
    changes = tree.changes()
    if len(changes) > limits["max_changed_files"]:
        raise PolicyViolation(f"changes {len(changes)} files; the limit is {limits['max_changed_files']}")
    for status, old, new, path in changes:
        if not path.isprintable() or denied(path):
            raise PolicyViolation(f"touches a protected path: {path!a}")
        if {old, new} - {"000000", "100644"}:
            raise PolicyViolation(f"touches an executable, symlink or submodule: {path}")
        if status == "D" and (TEST_PATH.search(path) or PurePosixPath(path).name in MANIFESTS | GENERATED):
            raise PolicyViolation(f"deletes a test, manifest or lockfile: {path}")
        if base and PurePosixPath(path).name in MANIFESTS:
            before = tree.blob(base, path)
            if before is not None and before != tree.blob("HEAD", path) and before == tree.blob("", path):
                raise PolicyViolation(f"reverts the dependency update in {path}")
    lines = 0
    for row in filter(None, tree.git("diff", "--cached", "--numstat", "-z", "--no-renames", "HEAD").decode("utf-8", "surrogateescape").split("\0")):
        added, removed, path = row.split("\t", 2)
        if added == "-":
            raise PolicyViolation(f"changes a binary file: {path}")
        if PurePosixPath(path).name not in GENERATED:
            lines += int(added) + int(removed)
    if lines > limits["max_changed_lines"]:
        raise PolicyViolation(f"changes {lines} lines outside lockfiles; the limit is {limits['max_changed_lines']}")
    diff = tree.git("diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "-U0", "HEAD").decode("utf-8", "replace")
    if any(line.startswith("+") and not line.startswith("+++ ") and SKIP_MARKER.search(line) for line in diff.splitlines()):
        raise PolicyViolation("adds a test-skip or lint-suppression marker")
    return [path for *_, path in changes]

def supported(paths):
    """Whether a pull request changes a dependency file some profile can verify."""
    names = {PurePosixPath(p).name for p in paths}
    return any(names & profile["files"] for profile in PROFILES.values())

def modules(src, paths):
    """Find the (profile, directory) pairs that own the given files, nearest first."""
    found = set()
    for path in paths:
        for name, profile in PROFILES.items():
            if name == "gradle" and not path.endswith((".java", ".kt", ".kts", ".gradle", ".toml", ".properties")):
                continue
            for parent in PurePosixPath(path).parents:
                if (Path(src) / parent / profile["manifest"]).is_file():
                    if name == "gradle" or PurePosixPath(path).name in profile["files"] or path.endswith(SOURCES[name]):
                        found.add((name, str(parent)))
                    break
    return sorted(found)
