import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
import registry_sources as s
import registry_cli as cli

SHA="a"*40
TREE="b"*40
HEAD="c"*40
REG=s.REGISTRY
REPO="author/theme-style"
ACTOR={"id":123,"login":"author","type":"User"}
MAINT={"id":34212276,"login":"owner","type":"User"}
POLICY={"maintainerIds":["34212276"]}
PROJECT={"metadataVersion":1,"id":"author.simple","name":"Sample","author":"Author","description":"Sample","version":1,"displayVersion":"1.0.0","minAppVersionCode":8,"requiredCapabilities":["diary.dynamic.v1"]}
REQUEST={"requestVersion":1,"themeId":"author.simple","version":1,"displayVersion":"1.0.0","repositoryId":"456","repositoryFullName":REPO,"sourceTag":"v1.0.0","sourceCommit":SHA}

class Fake:
    def __init__(self):
        self.responses={};self.calls=[]
    def json(self,m,p,body=None,**kw):
        self.calls.append((m,p))
        if (m,p) not in self.responses:raise AssertionError("unexpected fake API "+p)
        return copy.deepcopy(self.responses[m,p])
    def put(self,p,value):
        self.responses["GET",p]=value
    def add_blob(self,path,data,mode="100644"):
        h=hashlib.sha1(f"blob {len(data)}".encode()+b"\0"+data).hexdigest()
        self.put(f"/repos/{REPO}/git/blobs/{h}",{"sha":h,"size":len(data),"encoding":"base64","content":base64.b64encode(data).decode()})
        return {"path":path,"mode":mode,"type":"blob","size":len(data),"sha":h}

def fake_source():
    api=Fake()
    rows=[api.add_blob(n,b) for n,b in {
        "theme.json":s.canonical(PROJECT),"README.md":b"sample README","LICENSE":b"sample fixture license",
        "src/global.json":b"{}", "src/home.json":b"{}", "src/diary/day-header.json":b"{}", "src/diary/entry.json":b"{}",
        "ignored-script.py":b"raise RuntimeError('must never execute')"
    }.items()]
    rows.extend([{"path":"src","mode":"040000","type":"tree"},{"path":"src/diary","mode":"040000","type":"tree"}])
    api.put(f"/repos/{REPO}/git/commits/{SHA}",{"sha":SHA,"tree":{"sha":TREE}})
    api.put(f"/repos/{REPO}/git/trees/{TREE}?recursive=1",{"sha":TREE,"truncated":False,"tree":rows})
    return api,rows

class WorkflowTokenTest(unittest.TestCase):
    def test_workflow_explicit_gh_token(self):
        with patch.dict(os.environ, {"GH_TOKEN":"test-token"}, clear=True):
            self.assertIsInstance(cli.api_for_workflow(),cli.GitHubClient)
        with patch.dict(os.environ, {"GITHUB_TOKEN":"test-token"}, clear=True):
            self.assertIsInstance(cli.api_for_workflow(),cli.GitHubClient)
        with patch.dict(os.environ, {}, clear=True),self.assertRaises(s.GateError):
            cli.api_for_workflow()

class SourcesTest(unittest.TestCase):
    def test_fixed_source_only_data(self):
        api,rows=fake_source()
        with tempfile.TemporaryDirectory() as tmp:
            project,hashes=s.fixed_source(api,REPO,SHA,Path(tmp)/"src")
            self.assertEqual(project,PROJECT)
            self.assertEqual(set(hashes),{"global.json","home.json","diary/day-header.json","diary/entry.json"})
            self.assertFalse((Path(tmp)/"ignored-script.py").exists())
            self.assertTrue((Path(tmp)/"theme.json").is_file())
        ignored=next(x for x in rows if x["path"]=="ignored-script.py")
        self.assertNotIn(("GET",f"/repos/{REPO}/git/blobs/{ignored['sha']}"),api.calls)
    def test_symlink_executable_and_unknown_src_reject(self):
        for mode,path in [("120000","src/global.json"),("100755","src/global.json"),("100644","src/run.py")]:
            with self.subTest(mode=mode,path=path):
                api,rows=fake_source()
                if path=="src/run.py":
                    rows.append(api.add_blob(path,b"bad",mode))
                else:
                    next(x for x in rows if x["path"]==path)["mode"]=mode
                api.put(f"/repos/{REPO}/git/trees/{TREE}?recursive=1",{"sha":TREE,"truncated":False,"tree":rows})
                with tempfile.TemporaryDirectory() as t,self.assertRaises(ValueError):
                    s.fixed_source(api,REPO,SHA,Path(t)/"src")
    def test_blob_contents_digest(self):
        api,rows=fake_source();b=rows[0]
        path=f"/repos/{REPO}/git/blobs/{b['sha']}"
        api.responses["GET",path]["content"]=base64.b64encode(b"x"*b["size"]).decode()
        with self.assertRaises(s.GateError):s.blob(api,REPO,b)
    def test_truncated_tree_and_request_path(self):
        api,rows=fake_source()
        api.put(f"/repos/{REPO}/git/trees/{TREE}?recursive=1",{"sha":TREE,"truncated":True,"tree":rows})
        with self.assertRaises(s.GateError):s.tree(api,REPO,SHA)
        self.assertEqual(s.request_path("author.simple@1"),"requests/author.simple/1.json")
        self.assertEqual(s.path_matches("requests/author.simple/1.json",REQUEST),"version")
        for key in ["../a@1","author.simple@0","builtin.one@1","author.simple@01","author.simple@1/..","x@2"]:
            with self.subTest(key=key),self.assertRaises(s.GateError):s.request_path(key)
        with self.assertRaises(s.GateError):s.path_matches("requests/author.simple/2.json",REQUEST)

class ApprovalTest(unittest.TestCase):
    def api(self,review_state="APPROVED",review_commit=HEAD, merged=True, merged_by=MAINT, reviewer=MAINT):
        api=Fake()
        p={"number":7,"base":{"ref":"main","repo":{"full_name":REG}},"head":{"sha":HEAD},"merge_commit_sha":SHA,"merged":merged,"state":"closed","merged_at":"2026-12-30T07:00:00Z","merged_by":merged_by,"user":ACTOR}
        api.put(f"/repos/{REG}/commits/{SHA}/pulls",[p])
        api.put(f"/repos/{REG}/pulls/7",p)
        api.put(f"/repos/{REG}/pulls/7/reviews?per_page=100&page=1",[{"id":4,"user":reviewer,"state":review_state,"commit_id":review_commit}])
        return api
    def test_exact_review_and_actual_merge(self):
        p=s.approved_pr(self.api(),REG,SHA,POLICY)
        self.assertEqual(p["user"]["id"],123)
    def test_stale_reject_no_review_wrong_author_merge(self):
        cases=[self.api(review_commit=TREE),self.api(review_state="CHANGES_REQUESTED"),self.api(merged=False),self.api(merged_by=ACTOR),self.api(reviewer=ACTOR)]
        for api in cases:
            with self.subTest(api=api.responses),self.assertRaises(s.GateError):
                s.approved_pr(api,REG,SHA,POLICY)
    def test_no_associated_merge_denied(self):
        api=self.api();api.put(f"/repos/{REG}/commits/{SHA}/pulls",[])
        with self.assertRaises(s.GateError):s.approved_pr(api,REG,SHA,POLICY)
    def test_single_maintainer_manual_explicit(self):
        api=self.api()
        api.responses["GET",f"/repos/{REG}/pulls/7"]["user"]=MAINT
        with self.assertRaises(s.GateError):s.approved_pr(api,REG,SHA,POLICY,manual=True,actor_id="123")
        self.assertEqual(s.approved_pr(api,REG,SHA,POLICY,manual=True,actor_id="34212276")["number"],7)

class ControllerGates(unittest.TestCase):
    def test_policy_production_off(self):
        # A runtime switch is not a static repository invariant. Exercise the disabled
        # state with an isolated policy, independently of an approved production PR.
        root=Path(__file__).resolve().parents[1]
        policy=s.read_policy(root)
        self.assertTrue(policy["requireImmutableReleases"])
        with tempfile.TemporaryDirectory() as tmp:
            fixture=Path(tmp)
            (fixture/"policy.json").write_bytes(s.canonical({**policy,"productionEnabled":False}))
            self.assertFalse(s.read_policy(fixture)["productionEnabled"])
            with self.assertRaisesRegex(s.GateError,"production disabled"):
                cli.runtime(fixture,REG)
    def test_policy_production_on_still_requires_trusted_main(self):
        root=Path(__file__).resolve().parents[1]
        policy=s.read_policy(root)
        with tempfile.TemporaryDirectory() as tmp:
            fixture=Path(tmp)
            (fixture/"policy.json").write_bytes(s.canonical({**policy,"productionEnabled":True}))
            self.assertTrue(s.read_policy(fixture)["productionEnabled"])
            with patch.dict(os.environ,{},clear=True),self.assertRaisesRegex(s.GateError,"trusted central main workflow"):
                cli.runtime(fixture,REG)
            with patch.dict(os.environ,{"GITHUB_ACTIONS":"true","GITHUB_REPOSITORY":REG,"GITHUB_REF":"refs/heads/feature"},clear=True),self.assertRaisesRegex(s.GateError,"trusted central main workflow"):
                cli.runtime(fixture,REG)
    def test_android_and_authorization_exact_reports(self):
        req={"requestId":"author.simple@1","repositoryId":"456","sourceCommit":SHA,"sourceTag":"v1.0.0","approvedRegistryCommit":HEAD}
        raw=s.canonical(req);receipt={"androidGateSha256":"d"*64}
        auth={"status":"passed","requestSha256":s.sha256(raw),"repositoryId":"456","sourceCommit":SHA,"sourceTag":"v1.0.0","approvedRegistryCommit":HEAD,"actorId":"123"}
        android={"status":"passed","androidCommit":s.ANDROID_COMMIT,"packageSha256":"d"*64,"testsExpected":3,"testsPassed":3,"verification":"UNVERIFIED","device":"emulator-5554","methods":list(cli.METHODS)}
        cli.check_gate_reports(auth,android,req,raw,receipt)
        for field,bad in [("status","failed"),("packageSha256","e"*64),("testsPassed",2),("methods",["fake"]*3),("device","user-device")]:
            with self.subTest(field=field),self.assertRaises(s.GateError):
                cli.check_gate_reports(auth,{**android,field:bad},req,raw,receipt)
        for field,bad in [("status","failed"),("requestSha256","e"*64),("repositoryId","999"),("sourceCommit",TREE),("approvedRegistryCommit",TREE)]:
            with self.subTest(field=field),self.assertRaises(s.GateError):
                cli.check_gate_reports({**auth,field:bad},android,req,raw,receipt)
    def test_catalog_public_active_immutable_only(self):
        dev={"status":"active"}
        theme={"themeId":"author.simple","status":"active","repositoryId":"456","repositoryFullName":REPO,"kind":"community","authorizedDeveloperIds":["123"],"description":"Description"}
        cat=SimpleNamespace(developers={"123":dev},themes={"author.simple":theme})
        internal={"requestId":"author.simple@1","repositoryId":"456","sourceRepository":REPO,"theme":PROJECT}
        report={"publicVerified":True,"immutable":True,"keyId":"official-1","releaseId":"90","packageSha256":"d"*64}
        state={"status":"published","request":internal,"publication":report}
        policy={"requireImmutableReleases":True}
        self.assertEqual(len(cli.catalog_for(policy,cat,[state])["themes"]),1)
        self.assertEqual(cli.catalog_for(policy,cat,[{**state,"status":"signed"}])["themes"],[])
        self.assertEqual(cli.catalog_for(policy,cat,[{**state,"publication":{**report,"immutable":False}}])["themes"],[])
        dev["status"]="revoked"
        self.assertEqual(cli.catalog_for(policy,cat,[state])["themes"],[])

if __name__=="__main__":
    unittest.main()
