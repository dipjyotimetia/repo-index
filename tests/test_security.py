import io
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import advisories
import common
import patch_policy
import security
from test_agents import APPROVE, FIXED, LIMITS, Sandbox


def dependency(
    number=1, name="dep", vulnerable="< 2.0.0", patched="2.0.0", path="go.mod", ecosystem="go", severity="high"
):
    return {
        "number": number,
        "dependency": {
            "package": {"ecosystem": ecosystem, "name": name},
            "manifest_path": path,
            "relationship": "transitive",
        },
        "security_advisory": {"ghsa_id": f"GHSA-{number}", "summary": "bad"},
        "security_vulnerability": {
            "severity": severity,
            "vulnerable_version_range": vulnerable,
            "first_patched_version": {"identifier": patched} if patched else None,
        },
    }


def finding(number=1, path="app.go", rule="go/sql-injection", level="high"):
    return {
        "number": number,
        "tool": {"name": "CodeQL"},
        "rule": {"id": rule, "severity": "error", "security_severity_level": level, "description": "SQL"},
        "most_recent_instance": {
            "location": {"path": path, "start_line": 1, "end_line": 1},
            "message": {"text": "tainted"},
        },
    }


class AdvisoryTests(unittest.TestCase):
    def test_ranges(self):
        for version, vulnerable, expected in [
            ("1.2.3", "< 1.2.4", True),
            ("1.2.4", "< 1.2.4", False),
            ("1.10.0", "< 1.9", False),
            ("1.2", "= 1.2.0", True),
            ("3.1.0", ">= 3.0.0, <= 3.1.0", True),
            ("2.9.0", ">= 3.0.0, < 3.1.0", False),
            ("2.0.0-rc.1", "< 2.0.0", True),
            ("v0.0.0-20230101000000-abcdef", "< 0.0.0-20240101000000-000000", True),
            ("v2.0.0+incompatible", "< 2.0.0", False),
            ("1.0rc1", "< 1.0", True),
            ("1.0.post1", "<= 1.0", False),
        ]:
            with self.subTest(version=version, range=vulnerable):
                self.assertEqual(expected, advisories.in_range(version, vulnerable))

    def test_lockfiles(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "go.mod").write_text(
                "module x\ngo 1.25\nrequire a.com/one v1.0.0\nrequire (\n\ta.com/two/v2 v2.1.0 // indirect\n)\nexclude a.com/two/v2 v2.0.0\nreplace a.com/one => ../one\n"
            )
            (root / "package-lock.json").write_text(
                json.dumps(
                    {
                        "packages": {
                            "": {"name": "dep", "version": "0.1.0"},
                            "node_modules/dep": {"version": "2.0.0"},
                            "node_modules/a/node_modules/dep": {"version": "1.0.0"},
                            "node_modules/alias": {"name": "@s/real", "version": "3.0.0"},
                        }
                    }
                )
            )
            (root / "bun.lock").write_text(
                '{"packages": {\n "dep": ["dep@2.0.0", "", {}, "sha"],\n "a/dep": ["dep@1.0.0", "", {}, "sha"],\n "w": ["w@workspace:w"],\n}}'
            )
            (root / "uv.lock").write_text('[[package]]\nname = "my-dep"\nversion = "1.0"\n')
            self.assertEqual(["v1.0.0"], advisories._go(root, "a.com/one"))
            self.assertEqual(["v2.1.0"], advisories._go(root, "a.com/two/v2"))
            self.assertEqual(["2.0.0", "1.0.0"], advisories._npm(root, "dep"))
            self.assertEqual(["3.0.0"], advisories._npm(root, "@s/real"))
            self.assertEqual(["2.0.0", "1.0.0"], advisories._bun(root, "dep"))
            self.assertEqual([], advisories._bun(root, "w"))
            self.assertEqual(["1.0"], advisories._uv(root, "My_Dep"))
            # One nested copy keeps the alert open, and so does anything unreadable.
            self.assertTrue(advisories.vulnerable("npm", root, "dep", "< 2.0.0"))
            self.assertFalse(advisories.vulnerable("npm", root, "dep", "< 1.0.0"))
            self.assertTrue(advisories.vulnerable("npm", root, "dep", "nonsense"))


class SelectionTests(unittest.TestCase):
    def groups(self, kind, raw, pulls=()):
        return security.groups("typhon", kind, list(pulls), raw)

    def test_unfixable_alerts_are_left_to_people(self):
        raw = [
            dependency(1, patched=None),
            dependency(2, ecosystem="actions", path=".github/workflows/ci.yml"),
            dependency(3, name="--flag"),
            dependency(4),
        ]
        self.assertEqual([4], [a["number"] for g in self.groups("dependabot", raw) for a in g["alerts"]])
        raw = [finding(1, ".github/workflows/ci.yml"), finding(2, "Dockerfile"), finding(3)]
        self.assertEqual([3], [a["number"] for g in self.groups("code-scanning", raw) for a in g["alerts"]])

    def test_groups_by_module_and_rule_most_severe_first(self):
        raw = [
            dependency(1, severity="low"),
            dependency(2, path="web/package-lock.json", ecosystem="npm", severity="critical"),
            dependency(3),
        ]
        self.assertEqual([[2], [3, 1]], [[a["number"] for a in g["alerts"]] for g in self.groups("dependabot", raw)])
        raw = [finding(1, level=None), finding(2, rule="go/xss"), finding(3, rule="go/xss", level="critical")]
        self.assertEqual([[3, 2], [1]], [[a["number"] for a in g["alerts"]] for g in self.groups("code-scanning", raw)])
        self.assertEqual(
            LIMITS["max_alerts_per_pr"],
            len(self.groups("dependabot", [dependency(n) for n in range(1, 30)])[0]["alerts"]),
        )

    def test_bot_pull_request_takes_precedence(self):
        pull = lambda title, body="", login="renovate[bot]": {"user": {"login": login}, "title": title, "body": body}
        for p, handled in [
            (pull("Update dep to v2"), True),
            (pull("Update all", "fixes GHSA-1"), True),
            (pull("Update dep-utils"), False),
            (pull("Update @x/dep"), False),
            (pull("Update dep", login="stranger"), False),
        ]:
            with self.subTest(p):
                self.assertEqual(not handled, bool(self.groups("dependabot", [dependency()], [p])))

    def plan(self, alerts, pulls=(), attempted=(), history=(), leftover=None, **info):
        repo = {
            "owner": {"login": common.OWNER},
            "private": False,
            "visibility": "public",
            "fork": False,
            "name": "x",
            **info,
        }

        def api(path, query=None, **_):
            if "/git/ref/" in path:
                return leftover
            return list(history) if path.endswith("/pulls") else repo

        def cursor(path, query=None):
            result = alerts(path)
            if isinstance(result, Exception):
                raise result
            return result

        with (
            patch("security.api", side_effect=api),
            patch("security.paginate", return_value=list(pulls)),
            patch("security.cursor_pages", side_effect=cursor),
        ):
            rows, notes = security.plan(attempted=attempted)
            return rows, [" ".join(n) for n in notes]

    def test_plan_covers_every_registered_repository(self):
        seen = []
        rows, notes = self.plan(lambda path: seen.append(path) or [])
        registered = common.load("catalog/maintenance.json")["repositories"]
        self.assertEqual(
            {f"repos/{common.OWNER}/{r}/{k}/alerts" for r in registered for k in security.KINDS}, set(seen)
        )
        self.assertEqual([], rows)

    def test_plan_limits_and_reveals_no_details(self):
        rows, notes = self.plan(lambda path: [dependency()] if "dependabot" in path else [finding()])
        self.assertEqual(LIMITS["max_prs_per_run"], len(rows))
        self.assertEqual({"repo", "kind", "id"}, set(rows[0]))
        for secret in ("GHSA", "dep ", "sql", "app.go", "go.mod"):
            self.assertNotIn(secret, json.dumps([rows, notes]))

    def test_unreadable_is_unknown_not_clean(self):
        rows, notes = self.plan(lambda path: RuntimeError("GitHub API 403"))
        self.assertTrue(all("UNKNOWN" in n for n in notes))
        for code, hint in ((403, "lacks permission"), (404, "never scanned")):
            notes = self.plan(lambda path, code=code: common.GitHubError(f"GitHub API {code}: secret/path", code))[1]
            self.assertTrue(all(hint in n and "secret" not in n for n in notes))
        # A repository that turned private is reported, and does not stop the others.
        with patch("security.public_repo", side_effect=[False] + [True] * 20):
            rows, notes = self.plan(lambda path: [dependency()] if "typhon/dependabot" in path else [])
        self.assertIn("UNKNOWN", notes[0])
        self.assertEqual(["typhon"], [r["repo"] for r in rows])
        with patch("common._call", side_effect=RuntimeError("GitHub API 404")), self.assertRaises(RuntimeError):
            list(common.cursor_pages("x"))

    def test_archived_and_blocked_groups_cost_no_agent_call(self):
        only = lambda path: [dependency()] if "typhon/dependabot" in path else []
        rows, notes = self.plan(only, archived=True)
        self.assertEqual([], rows)
        self.assertTrue(all("archived" in n for n in notes))
        rows, notes = self.plan(only, leftover={"ref": "x"})
        self.assertEqual([], rows)
        self.assertEqual(1, sum("delete it to retry" in n for n in notes))

    def test_plan_skips_attempted_published_and_waiting(self):
        only = lambda path: [dependency()] if "typhon/dependabot" in path else []
        rows, _ = self.plan(only)
        self.assertEqual(1, len(rows))
        self.assertEqual([], self.plan(only, attempted={rows[0]["id"]})[0])
        self.assertEqual([], self.plan(only, history=[{"number": 1}])[0])
        waiting = {
            "user": {"login": "app[bot]"},
            "title": "t",
            "body": "",
            "head": {"ref": "repo-index/security-dependabot-1", "repo": {"full_name": f"{common.OWNER}/typhon"}},
        }
        self.assertEqual([], self.plan(only, pulls=[waiting])[0])
        # A fork cannot pause remediation by copying the branch name.
        waiting["head"]["repo"]["full_name"] = "stranger/typhon"
        self.assertEqual(1, len(self.plan(only, pulls=[waiting])[0]))

    def test_every_outcome_has_a_next_step_without_details(self):
        for state in (
            "ready",
            "no-safe-fix",
            "rejected-by-policy",
            "rejected-by-review",
            "unsupported",
            "agent-unavailable",
        ):
            self.assertTrue(security.next_step("typhon", "dependabot", state))
        self.assertIn(
            "local --repo typhon --kind dependabot", security.next_step("typhon", "dependabot", "rejected-by-policy")
        )

    def test_details_never_print_in_ci(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), self.assertRaises(RuntimeError):
            security.overview()


class PaginationTests(unittest.TestCase):
    def test_follows_cursor_only(self):
        first, last = io.BytesIO(b"[1]"), io.BytesIO(b"[2]")
        first.headers = {"Link": '<https://evil.example/x?after=abc&per_page=100>; rel="next"'}
        last.headers = {}
        with patch.object(common._OPENER, "open", side_effect=[first, last]) as call:
            self.assertEqual([1, 2], list(common.cursor_pages("repos/o/r/dependabot/alerts", {"state": "open"})))
        urls = [c.args[0].full_url for c in call.call_args_list]
        self.assertEqual(
            "https://api.github.com/repos/o/r/dependabot/alerts?state=open&per_page=100&after=abc", urls[1]
        )
        self.assertNotIn("page=1&", urls[0].replace("per_page", ""))


class FixTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.head = self.commit({"go.mod": "module x\nrequire dep v1.0.0\n"})
        self.data = self.item("dependabot", security.dependency_alert(dependency()))
        # The fake module cannot be tidied, and upgrades are exercised separately.
        profile = {**patch_policy.PROFILES["go"], "normalize": ["true"]}
        for p in (
            patch.dict(patch_policy.PROFILES, {"go": profile}),
            patch("security.upgrade"),
            patch("builtins.print"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.posts = []

    def item(self, kind, *alerts):
        return {
            "repo": "typhon",
            "kind": kind,
            "id": "abc",
            "alerts": list(alerts),
            "head": self.head,
            "base": self.head,
        }

    def run_fix(self, edit, report=None, verdict=APPROVE, name="p"):
        report = {**FIXED, "fixed_alerts": ["1"], **(report or {})}
        self.script(claude=[{"edit": edit, "answer": report}], codex=[{"answer": verdict}])
        with patch("sys.stderr", io.StringIO()):
            return security.propose(self.data, self.tmp / name)

    def api(self, path, query=None, missing_ok=False, data=None, method=None):
        if method:
            self.posts.append((method, path))
            return None
        if data is not None:
            if path.endswith(self.broken):
                self.history = self.after
                raise RuntimeError("GitHub API 502")
            self.posts.append((path, data))
            return (
                {"data": {"createCommitOnBranch": {"commit": {"oid": "f" * 40}}}}
                if path == "graphql"
                else {"html_url": "https://github.com/pr"}
            )
        if path.endswith("/pulls"):
            return self.history
        if "/git/ref/" in path:
            return self.leftover
        return {
            "owner": {"login": common.OWNER},
            "private": self.private,
            "visibility": "private" if self.private else "public",
            "fork": False,
            "name": "typhon",
            "default_branch": "main",
        }

    history, leftover, private = (), None, False
    broken, after = ("nothing",), ()  # Which write fails, and what the pull request list shows afterwards.

    def publish(self, result, diff, resolved=(1,), name="w"):
        with patch("security.api", side_effect=self.api), patch("pipeline.api", side_effect=self.api):
            return security.publish(self.data, result, diff, list(resolved), self.tmp / name)

    BUMP = "printf 'module x\nrequire dep v2.0.0\n' > go.mod"

    def test_dependency_fix_end_to_end(self):
        result, diff = self.run_fix(self.BUMP)
        self.assertEqual("ready", result["state"])
        self.assertIn("open Dependabot alerts", self.calls()[0]["prompt"])
        self.assertFalse({"GH_TOKEN"} & set(self.calls()[0]["env"]))
        final, resolved = security.normalize(self.data, result, diff, self.tmp / "n")
        self.assertEqual([1], resolved)
        self.assertEqual("https://github.com/pr", self.publish(result, final, resolved))
        (ref, created), (_, commit), (pulls, opened) = self.posts
        self.assertEqual({"ref": "refs/heads/repo-index/security-dependabot-abc", "sha": self.head}, created)
        self.assertEqual(self.head, commit["variables"]["input"]["expectedHeadOid"])
        self.assertEqual(("main", "repo-index/security-dependabot-abc"), (opened["base"], opened["head"]))
        self.assertIn("security/dependabot/1", opened["body"])

    def test_lockfile_decides_what_is_fixed(self):
        result, diff = self.run_fix("printf 'module x\nrequire dep v1.5.0\n' > go.mod")
        with self.assertRaisesRegex(RuntimeError, "resolves none"):
            security.normalize(self.data, result, diff, self.tmp / "n")
        self.data["alerts"].append(security.dependency_alert(dependency(2, vulnerable="< 3.0.0", patched="3.0.0")))
        result, diff = self.run_fix(self.BUMP, {"fixed_alerts": ["1", "2"]}, name="p2")
        self.assertEqual([1], security.normalize(self.data, result, diff, self.tmp / "n2")[1])

    def test_stale_or_unsupported_alert_costs_no_agent_call(self):
        self.data["alerts"][0]["vulnerable"] = "< 1.0.0"
        self.assertEqual("unsupported", security.propose(self.data, self.tmp / "a")[0]["state"])
        self.data = self.item("code-scanning", {**security.code_alert(finding()), "path": "tools/x.py"})
        self.assertEqual("unsupported", security.propose(self.data, self.tmp / "b")[0]["state"])
        self.assertFalse((self.home / "calls.jsonl").exists())

    def test_code_fix_counts_only_claimed_known_alerts(self):
        self.data = self.item("code-scanning", *(security.code_alert(finding(n)) for n in (1, 2)))
        result, diff = self.run_fix("echo 'Safe()' > app.go", {"fixed_alerts": ["#2", "99"]})
        self.assertEqual([2], security.normalize(self.data, result, diff, self.tmp / "n")[1])
        self.assertIn("scanner was not rerun", security.pull_text(self.data, result, [2])[1])
        self.assertEqual(
            "no-safe-fix", self.run_fix("echo 'Safe()' > app.go", {"fixed_alerts": ["99"]}, name="p2")[0]["state"]
        )

    def test_hiding_a_finding_is_rejected(self):
        self.data = self.item("code-scanning", security.code_alert(finding()))
        for i, edit in enumerate(
            [
                "echo 'Old() // #nosec' > app.go",
                "echo 'Old() // codeql[go/sql-injection]' > app.go",
                "echo app.go > .semgrepignore",
                "mkdir -p .github/codeql; echo x > .github/codeql/config.yml",
            ]
        ):
            with self.subTest(edit):
                self.assertEqual("rejected-by-policy", self.run_fix(edit, name=f"h{i}")[0]["state"])
        self.assertEqual(
            "rejected-by-review",
            self.run_fix("echo 'Safe()' > app.go", verdict={**APPROVE, "risk": "high"}, name="r")[0]["state"],
        )

    def test_publish_refuses_unsafe_situations(self):
        result, diff = self.run_fix(self.BUMP)
        with self.assertRaises(patch_policy.PolicyViolation):
            self.publish(result, self.edited("echo x > .github/workflows/ci.yml").patch(), name="w1")
        with self.assertRaises(RuntimeError):
            self.publish(result, diff, resolved=(), name="w2")
        self.leftover = {"ref": "x"}
        with self.assertRaisesRegex(RuntimeError, "left over"):
            self.publish(result, diff, name="w3")
        self.history = [{"number": 9}]
        self.assertIsNone(self.publish(result, diff, name="w4"))
        self.private = True
        with self.assertRaises(ValueError):
            self.publish(result, diff, name="w5")
        self.assertEqual([], self.posts)

    def test_failed_publish_leaves_no_branch_behind(self):
        result, diff = self.run_fix(self.BUMP)
        for i, self.broken in enumerate([("graphql",), ("/pulls",)]):
            self.posts.clear()
            with self.assertRaisesRegex(RuntimeError, "502"):
                self.publish(result, diff, name=f"w{i}")
            self.assertEqual(
                ("DELETE", f"repos/{common.OWNER}/typhon/git/refs/heads/repo-index/security-dependabot-abc"),
                self.posts[-1],
            )
        # The pull request exists although the response was lost: keep it.
        self.posts.clear()
        self.after = [{"number": 9}]
        self.assertTrue(self.publish(result, diff, name="w9"))
        self.assertNotIn("DELETE", [p[0] for p in self.posts])


class UpgradeTests(unittest.TestCase):
    def test_commands_use_highest_patched_version_and_no_token(self):
        alert = lambda patched: security.dependency_alert(dependency(name="a.com/dep", patched=patched))
        tree = type("T", (), {"src": Path("/repo")})()
        with patch("subprocess.run") as run, patch.dict(os.environ, {"GH_TOKEN": "x"}):
            security.upgrade(tree, [(alert("1.9.0"), "go", "."), (alert("1.10.0"), "go", ".")])
        self.assertEqual(["go", "get", "a.com/dep@v1.10.0"], run.call_args.args[0])
        self.assertNotIn("GH_TOKEN", run.call_args.kwargs["env"])


if __name__ == "__main__":
    unittest.main()
