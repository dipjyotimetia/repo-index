import re
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from common import ROOT, public_repo, check_catalog, OWNER
from discover import collect
from maintenance import classify
from unittest.mock import patch

def repo(name="restura",**kwargs):
    return {"name":name,"owner":{"login":OWNER},"private":False,"visibility":"public",
            "fork":False,"id":123,"archived":False,**kwargs}

class CatalogueTests(unittest.TestCase):
    def test_inventory_boundary(self):
        self.assertTrue(public_repo(repo()))
        for obj in [repo(private=True),repo(visibility="private"),repo(fork=True),repo(owner={"login":"other"}),repo("screenshots"),repo("repo-index")]:
            self.assertFalse(public_repo(obj))
    def test_partial_discovery_fails_closed(self):
        for found in (None,repo(private=True),repo("renamed")):
            with patch("discover.project_index",return_value={"typhon":{}}),self.assertRaisesRegex(ValueError,"typhon"):
                collect(lambda name:found,lambda name:None)
    def test_only_catalogued_repositories_are_looked_up(self):
        asked=[]
        with patch("discover.project_index",return_value={"typhon":{}}):
            out=collect(lambda name:asked.append(name) or repo(name),lambda name:None)
        self.assertEqual(["typhon"],asked)
        self.assertEqual({"repositories"},set(out))
        self.assertEqual("none",out["repositories"]["typhon"]["release_status"])
    def test_published_pages_match_the_catalogue(self):
        projects={p["repo"] for p in check_catalog()[0]}
        for page in ("README.md","docs/index.html","docs/llms.txt"):
            text=(ROOT/page).read_text(encoding="utf-8")
            self.assertEqual(projects,set(re.findall(rf"https://github.com/{OWNER}/([\w.-]+)",text))-{"repo-index"},page)
        self.assertNotRegex((ROOT/"docs/llms.txt").read_text(encoding="utf-8"),r"\]\((?!https://)")
    def test_readme_has_a_live_tag_badge_per_project(self):
        text=(ROOT/"README.md").read_text(encoding="utf-8")
        self.assertEqual(sorted(p["repo"] for p in check_catalog()[0]),sorted(re.findall(rf"img\.shields\.io/github/v/tag/{OWNER}/([\w.-]+)\?",text)))
    def test_invalid_release_lookup_aborts(self):
        def fail(_): raise RuntimeError("rate limit")
        with patch("discover.project_index",return_value={"restura":{}}):
            with self.assertRaises(RuntimeError):
                collect(repo,fail)
    def test_editorial_catalog(self):
        p,t=check_catalog()
        self.assertTrue(p)
        self.assertTrue(t)
    def test_false_green(self):
        pr={"number":1,"head":{"sha":"abc"}}
        self.assertEqual("pending-or-unknown",classify("restura",pr,[],{"state":"pending"})["state"])
        checks=[{"id":1,"name":"CI","head_sha":"abc","status":"completed","conclusion":"failure","app":{"id":1}}]
        self.assertEqual("failure-observed",classify("restura",pr,checks,{"state":"success"})["state"])
        checks.append({"id":2,"name":"CI","head_sha":"abc","status":"completed","conclusion":"success","app":{"id":1}})
        self.assertEqual("no-failure-observed",classify("restura",pr,checks,{"state":"success"})["state"])
        self.assertEqual("pending-or-unknown",classify("restura",pr,[{**checks[0],"head_sha":"old"}],{"state":"success"})["state"])
if __name__=="__main__": unittest.main()
