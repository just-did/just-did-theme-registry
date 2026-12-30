import base64, copy, hashlib, sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from registry_state import StateStore, state_path
from package_pipeline import canonical
from theme_pack import digest

def blob(raw):return hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()
class ApiError(Exception):
    def __init__(self,status): self.status=status
class Fake:
    def __init__(self):self.files={};self.calls=[];self.branch=True;self.fail_put=None;self.truncated=False
    def json(self,method,path,body=None):
        self.calls.append((method,path,body))
        if path.endswith("/git/ref/heads/release-state"):
            if not self.branch:raise ApiError(404)
            return {"ref":"refs/heads/release-state","object":{"sha":"a"*40}}
        if path.endswith("/git/trees/release-state?recursive=1"):
            return {"truncated":self.truncated,"tree":[{"path":p,"type":"blob","mode":"100644"} for p in self.files]}
        p=path.split("/contents/")[1].split("?")[0]
        if method=="GET":
            if p not in self.files:raise ApiError(404)
            raw=self.files[p]
            return {"type":"file","path":p,"encoding":"base64","content":base64.encodebytes(raw).decode(),"sha":blob(raw)}
        assert method=="PUT" and body["branch"]=="release-state"
        if self.fail_put:raise ApiError(self.fail_put)
        if p in self.files:
            if body.get("sha")!=blob(self.files[p]):raise ApiError(409)
        elif "sha" in body:raise ApiError(422)
        self.files[p]=base64.b64decode(body["content"])
        return {"content":{"sha":blob(self.files[p])}}
def fixtures():
    r={"requestVersion":1,"requestId":"example.simple@1","repositoryId":"123","sourceRepository":"owner/theme","sourceTag":"v1.0.0","sourceCommit":"a"*40,"approvedRegistryCommit":"b"*40,"toolCommit":"c"*40,"theme":{"metadataVersion":1,"id":"example.simple","name":"Demo","author":"Author","description":"Example","version":1,"displayVersion":"1.0.0","minAppVersionCode":8,"requiredCapabilities":["diary.dynamic.v1"]}}
    raw=canonical(r);rc={"receiptVersion":1,"request":r,"requestSha256":digest(raw),"requestBase64":base64.b64encode(raw).decode(),"keyId":"official-1","toolSha256":{"theme_pack.py":"1"*64,"package_pipeline.py":"2"*64},"preparedSha256":"3"*64,"manifestSha256":"4"*64,"androidGateSha256":"5"*64}
    rh=digest(canonical(rc))
    sr={"receiptVersion":1,**{k:r[k] for k in ("requestId","sourceRepository","sourceCommit","repositoryId","sourceTag","approvedRegistryCommit","toolCommit")},"approvalSha256":rh,"manifestSha256":rc["manifestSha256"],"keyId":"official-1","packageSha256":"6"*64,"packageBytes":123}
    report={**{k:sr[k] for k in ("requestId","sourceRepository","sourceCommit","repositoryId","sourceTag","keyId","packageSha256","packageBytes")},"releaseId":999,"assetId":998,"publicVerified":True,"draft":False,"prerelease":False,"immutable":True,"signer":"official","testPrivate":False}
    return r,rc,rh,sr,digest(canonical(sr)),report
class StateTests(unittest.TestCase):
    def setUp(self):
        self.api=Fake();self.s=StateStore(self.api,"owner/registry");self.r,self.rc,self.rh,self.sr,self.sh,self.report=fixtures()
    def reserve(self,run=1):return self.s.reserve(self.r,self.rc,self.rh,run,1)
    def freeze(self,artifact=123,run=1):return self.s.freeze(self.r,self.rc,self.rh,self.sr,self.sh,artifact,run,1)
    def test_lifecycle(self):
        self.assertEqual(self.s.get(self.r["requestId"]),(None,None))
        self.assertEqual(self.reserve()["mode"],"new")
        with self.assertRaises(ValueError):self.reserve()
        with self.assertRaises(ValueError):self.freeze(run=2)
        self.assertEqual(self.freeze()["status"],"signed")
        self.assertEqual(self.freeze()["signedArtifactId"],123)
        self.assertEqual(self.reserve(2)["mode"],"resume")
        with self.assertRaises(ValueError):self.freeze(999)
        self.assertEqual(self.s.mark_published(self.report)["status"],"published")
        self.assertEqual(self.s.mark_published(self.report)["status"],"published")
        self.assertEqual(self.reserve(2)["mode"],"published")
        self.assertEqual(len(self.s.list_states()),1)
        self.s.write_catalog({"themes":[]});self.s.write_catalog({"themes":[]})
        puts=[body for method,path,body in self.api.calls if method=="PUT"]
        self.assertTrue(all(b["branch"]=="release-state" for b in puts))
        self.assertNotIn("sha",puts[0]);self.assertIn("sha",puts[1])
    def test_missing_branch(self):
        self.api.branch=False
        with self.assertRaisesRegex(ValueError,"administrator"):self.reserve()
        self.assertFalse(self.api.files)
    def test_cas_conflicts(self):
        for code in (409,422):
            self.api.fail_put=code
            with self.assertRaisesRegex(ValueError,"CAS"):self.reserve()
            self.assertFalse(self.api.files)
        self.api.fail_put=None;self.reserve();self.api.fail_put=409
        with self.assertRaisesRegex(ValueError,"CAS"):self.freeze()
        with self.assertRaisesRegex(ValueError,"do not re-sign"):self.reserve()
    def test_receipt_and_gate_mismatch(self):
        with self.assertRaises(ValueError):self.s.reserve(self.r,self.rc,"0"*64,1,1)
        self.reserve()
        changed=copy.deepcopy(self.rc);changed["androidGateSha256"]="9"*64
        with self.assertRaises(ValueError):self.s.reserve(self.r,changed,digest(canonical(changed)),1,1)
        wrong={**self.sr,"approvalSha256":"9"*64}
        with self.assertRaises(ValueError):self.s.freeze(self.r,self.rc,self.rh,wrong,digest(canonical(wrong)),1,1,1)
    def test_publication_mismatch(self):
        self.reserve();self.freeze()
        for key,bad in (("sourceCommit","b"*40),("packageBytes",99),("publicVerified",False),("draft",True),("prerelease",True),("assetId",0),("signer","test"),("testPrivate",True)):
            with self.assertRaises(ValueError):self.s.mark_published({**self.report,key:bad})
        self.s.mark_published(self.report)
        with self.assertRaises(ValueError):self.s.mark_published({**self.report,"assetId":99})
    def test_paths_and_trees(self):
        for rid in ("../../evil@1","builtin.v1@2","example.simple@01","example.simple@2147483648","foo@1"):
            with self.assertRaises(ValueError):state_path(rid)
        with self.assertRaises(ValueError):StateStore(self.api,"owner/registry","main")
        self.api.truncated=True
        with self.assertRaises(ValueError):self.s.list_states()
    def test_state_tamper(self):
        self.reserve();p=state_path(self.r["requestId"])
        bad=self.s.get(self.r["requestId"])[0];bad["receiptSha256"]="f"*64;self.api.files[p]=canonical(bad)
        with self.assertRaises(ValueError):self.s.get(self.r["requestId"])
if __name__=="__main__":unittest.main()
