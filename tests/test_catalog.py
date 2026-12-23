import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from common import public_repo, check_catalog, OWNER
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
        with patch("discover.project_index",return_value={"restura":{},"typhon":{}}):
            with self.assertRaises(ValueError):
                collect([repo()],lambda name:None)
    def test_new_repo_requires_curation(self):
        with patch("discover.project_index",return_value={"restura":{}}):
            out=collect([repo(),repo("new"),repo("invisible",private=True)],lambda name:None)
        self.assertEqual(["new"],out["unreviewed"])
        self.assertEqual(["restura"],list(out["repositories"]))
    def test_invalid_release_lookup_aborts(self):
        def fail(_): raise RuntimeError("rate limit")
        with patch("discover.project_index",return_value={"restura":{}}):
            with self.assertRaises(RuntimeError):
                collect([repo()],fail)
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
