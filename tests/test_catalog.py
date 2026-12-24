import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from unittest.mock import patch

import discover
import generate
import maintenance
from common import (
    OWNER,
    ROOT,
    CatalogError,
    GitHubError,
    check_catalog,
    check_project,
    load,
    load_snapshot,
    public_repo,
    run,
)
from discover import collect
from maintenance import classify


def repo(name="restura", **kwargs):
    return {
        "name": name,
        "owner": {"login": OWNER},
        "private": False,
        "visibility": "public",
        "fork": False,
        "id": 123,
        "archived": False,
        **kwargs,
    }


class CatalogueTests(unittest.TestCase):
    def test_inventory_boundary(self):
        self.assertTrue(public_repo(repo()))
        for obj in [
            repo(private=True),
            repo(visibility="private"),
            repo(fork=True),
            repo(owner={"login": "other"}),
            repo("screenshots"),
            repo("repo-index"),
        ]:
            self.assertFalse(public_repo(obj))

    def test_partial_discovery_fails_closed(self):
        for found in (None, repo(private=True), repo("renamed")):
            with (
                patch("discover.project_index", return_value={"typhon": {}}),
                self.assertRaisesRegex(ValueError, "typhon"),
            ):
                collect(lambda name, found=found: found, lambda name: None)

    def test_only_catalogued_repositories_are_looked_up(self):
        asked = []
        with patch("discover.project_index", return_value={"typhon": {}}):
            out = collect(lambda name: asked.append(name) or repo(name), lambda name: None)
        self.assertEqual(["typhon"], asked)
        self.assertEqual({"repositories"}, set(out))
        self.assertEqual("none", out["repositories"]["typhon"]["release_status"])

    def test_published_pages_match_the_catalogue(self):
        projects = {p["repo"] for p in check_catalog()[0]}
        for page in ("README.md", "docs/index.html", "docs/llms.txt"):
            text = (ROOT / page).read_text(encoding="utf-8")
            self.assertEqual(
                projects, set(re.findall(rf"https://github.com/{OWNER}/([\w.-]+)", text)) - {"repo-index"}, page
            )
        self.assertNotRegex((ROOT / "docs/llms.txt").read_text(encoding="utf-8"), r"\]\((?!https://)")

    def test_readme_has_a_live_tag_badge_per_project(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(
            sorted(p["repo"] for p in check_catalog()[0]),
            sorted(re.findall(rf"img\.shields\.io/github/v/tag/{OWNER}/([\w.-]+)\?", text)),
        )

    def test_invalid_release_lookup_aborts(self):
        def fail(_):
            raise RuntimeError("rate limit")

        with patch("discover.project_index", return_value={"restura": {}}):
            with self.assertRaises(RuntimeError):
                collect(repo, fail)

    def test_editorial_catalog(self):
        p, t = check_catalog()
        self.assertTrue(p)
        self.assertTrue(t)

    def test_false_green(self):
        pr = {"number": 1, "head": {"sha": "abc"}}
        self.assertEqual("pending-or-unknown", classify("restura", pr, [], {"state": "pending"})["state"])
        checks = [
            {"id": 1, "name": "CI", "head_sha": "abc", "status": "completed", "conclusion": "failure", "app": {"id": 1}}
        ]
        self.assertEqual("failure-observed", classify("restura", pr, checks, {"state": "success"})["state"])
        checks.append(
            {"id": 2, "name": "CI", "head_sha": "abc", "status": "completed", "conclusion": "success", "app": {"id": 1}}
        )
        self.assertEqual("no-failure-observed", classify("restura", pr, checks, {"state": "success"})["state"])
        self.assertEqual(
            "pending-or-unknown",
            classify("restura", pr, [{**checks[0], "head_sha": "old"}], {"state": "success"})["state"],
        )


class MessageTests(unittest.TestCase):
    def test_catalogue_errors_name_the_project_and_field(self):
        good = load("catalog/projects.json")[0]
        taxonomy = load("catalog/taxonomy.json")
        check_project(good, taxonomy, "demo")
        changes = {
            "category": "nope",
            "maturity": "nope",
            "featured": "yes",
            "summary": " ",
            "technologies": [""],
            "docs": "http://x",
        }
        for field, value in changes.items():
            with self.assertRaisesRegex(CatalogError, f"demo: '{field}'"):
                check_project({**good, field: value}, taxonomy, "demo")
        with self.assertRaisesRegex(CatalogError, "demo: 'docs' is missing"):
            check_project({k: v for k, v in good.items() if k != "docs"}, taxonomy, "demo")
        with self.assertRaisesRegex(CatalogError, "no data for brand-new.*discover.py"):
            load_snapshot([*load("catalog/projects.json"), {"repo": "brand-new"}])

    def test_expected_errors_are_one_line_and_bugs_are_not_hidden(self):
        def fail(error):
            def main():
                raise error

            return main

        with (
            self.assertRaisesRegex(SystemExit, "GitHub API 403: secret"),
            patch.dict("os.environ", {"GITHUB_ACTIONS": ""}),
        ):
            run(fail(GitHubError("GitHub API 403: secret", 403)))
        with self.assertRaises(SystemExit) as raised:
            run(fail(GitHubError("GitHub API 403: secret", 403)), private=True)
        self.assertNotIn("secret", str(raised.exception))
        with self.assertRaises(KeyError):
            run(fail(KeyError("bug")))

    def test_help_does_not_run_the_script(self):
        for name in ("discover", "maintenance", "validate", "generate"):
            done = subprocess.run(
                [sys.executable, str(ROOT / f"scripts/{name}.py"), "--help"], capture_output=True, text=True, check=True
            )
            self.assertIn("usage:", done.stdout)


class AuditTests(unittest.TestCase):
    policy = {"repositories": ["typhon", "nightporter"], "bot_accounts": ["renovate[bot]"]}

    def observe(self):
        head = {"sha": "abc", "repo": {"full_name": f"{OWNER}/typhon"}}
        pulls = [
            {"number": n, "user": {"login": login}, "head": head} for n, login in ((1, "renovate[bot]"), (2, "someone"))
        ]

        def api(path, query=None):
            if "nightporter" in path:
                raise GitHubError("GitHub API 403: x", 403)
            if path.endswith("/check-runs"):
                return {
                    "check_runs": [
                        {"id": 1, "name": "CI", "head_sha": "abc", "status": "completed", "conclusion": "failure"}
                    ]
                }
            if path.endswith("/status"):
                return {"statuses": []}
            return {"state": "open", "head": head, "mergeable_state": "dirty"} if "/pulls/" in path else repo("typhon")

        with patch("maintenance.api", side_effect=api), patch("maintenance.paginate", return_value=pulls):
            return maintenance.observe(self.policy)

    def test_report_shows_failures_and_unreadable_repositories(self):
        result, errors = self.observe()
        self.assertEqual([(1, "failure-observed", True)], [(r["pr"], r["state"], r["conflicted"]) for r in result])
        self.assertEqual([{"repo": "nightporter", "state": "unknown", "reason": "GitHub API 403"}], errors)
        text = maintenance.report(result, errors)
        self.assertIn("pull/1) | Failing, merge conflict |", text)
        self.assertIn("| nightporter |  | Could not be read (GitHub API 403) |", text)
        self.assertNotIn("| ---", maintenance.report([], []))


class PageTests(unittest.TestCase):
    def test_card_escapes_text_and_shows_the_licence(self):
        row = {**generate.collect()[0][0], "summary": "<b>x</b>", "license": "MIT"}
        taxonomy = load("catalog/taxonomy.json")
        self.assertIn("&lt;b&gt;x", generate.card(row, taxonomy))
        self.assertIn("· MIT", generate.card(row, taxonomy))
        for missing in (None, "NOASSERTION"):
            self.assertIn("No licence detected", generate.card({**row, "license": missing}, taxonomy))

    def test_refresh_lists_what_changed(self):
        old = {"a": {"latest_release": None, "topics": []}, "gone": {}}
        new = {"a": {"latest_release": "v1", "topics": []}}
        self.assertEqual(
            [("a", "latest_release", "none", "v1"), ("gone", "listed", "yes", "no")], discover.changes(old, new)
        )


GH = r"""#!/usr/bin/env python3
import os, pathlib, sys
home = pathlib.Path(os.environ["HOME"])
args = sys.argv[1:]
with open(home / "gh.log", "a") as log:
    log.write(" ".join(args[:3]) + "\n")
if args[1] == "list":
    print(os.environ.get("OPEN", ""))
elif args[1] == "view":
    print(os.environ["AUTHORS"])
elif args[1] == "create":
    print("https://github.com/x/pull/2")
"""
BOT = "41898282+github-actions[bot]@users.noreply.github.com"


class OpenPullRequestTests(unittest.TestCase):
    files = [
        "catalog/projects.json",
        "catalog/snapshot.json",
        "README.md",
        "docs/catalog.json",
        "docs/index.html",
        "docs/llms.txt",
    ]

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
            cwd=self.work,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.work = self.home / "work"
        (self.home / "bin").mkdir()
        (self.home / "bin/gh").write_text(GH)
        (self.home / "bin/gh").chmod(0o755)
        self.page = self.home / "page.md"
        self.env = {
            "PATH": f"{self.home}/bin:{os.environ['PATH']}",
            "HOME": str(self.home),
            "GITHUB_RUN_ID": "9",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_STEP_SUMMARY": str(self.page),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        for name in self.files:
            (self.work / name).parent.mkdir(parents=True, exist_ok=True)
            (self.work / name).write_text("one\n")
        subprocess.run(["git", "init", "-q", "--bare", str(self.home / "origin")], check=True)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", str(self.home / "origin"))
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.git("push", "-q", "origin", "main")
        self.git("switch", "-qc", "catalog-refresh/1-1")
        (self.work / "README.md").write_text("two\n")
        self.git("commit", "-qam", "older refresh")
        self.git("push", "-q", "origin", "catalog-refresh/1-1")
        self.git("switch", "-q", "main")

    def open(self, text, mode="replace", authors=BOT, existing=True):
        (self.work / "README.md").write_text(text)
        env = {
            **self.env,
            "AUTHORS": authors,
            "OPEN": "1\tcatalog-refresh/1-1\thttps://github.com/x/pull/1" if existing else "",
        }
        subprocess.run(
            ["bash", str(ROOT / "scripts/open_pr.sh"), "catalog-refresh", "Refresh", "/dev/null", mode],
            cwd=self.work,
            env=env,
            check=True,
            capture_output=True,
        )
        log = self.home / "gh.log"
        calls = [line.split()[1] for line in log.read_text().splitlines()] if log.exists() else []
        return calls, self.page.read_text()

    def test_no_change(self):
        calls, page = self.open("one\n")
        self.assertEqual([], calls)
        self.assertIn("Nothing changed", page)

    def test_first_pull_request(self):
        calls, page = self.open("three\n", existing=False)
        self.assertEqual(["list", "create"], calls)
        self.assertIn("Approve its workflow run", page)

    def test_newer_refresh_replaces_its_own_pull_request(self):
        self.assertEqual(["list", "view", "create", "close"], self.open("three\n")[0])

    def test_same_content_is_left_alone(self):
        calls, page = self.open("two\n")
        self.assertEqual(["list"], calls)
        self.assertIn("already has these changes", page)

    def test_other_peoples_commits_and_curation_are_never_replaced(self):
        for options in ({"authors": f"{BOT} me@example.invalid"}, {"mode": ""}):
            with self.subTest(options):
                calls, page = self.open("three\n", **options)
                self.assertNotIn("create", calls)
                self.assertIn("still open", page)


if __name__ == "__main__":
    unittest.main()
