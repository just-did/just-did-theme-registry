"""Private publisher smoke boundaries; no real GitHub or key credentials."""
import sys,json,base64,hashlib,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from integration_smoke import guard,source_matches,THEME,FILES,REGISTRY,TARGET
ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/"tests/fixtures/android-candidate/src"
COMMIT="a"*40
TREE="b"*40
ENV={"GITHUB_ACTIONS":"true","GITHUB_REPOSITORY":REGISTRY,"GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"workflow_dispatch","GITHUB_ACTOR_ID":"34212276","GITHUB_SHA":"c"*40}

class FakeSource:
    def __init__(self):
        self.data={"theme.json":json.dumps(THEME).encode(),**{"src/"+f:(FIXTURE/f).read_bytes() for f in FILES}}
    def json(self,method,path):
        assert method=="GET" and path.startswith("/repos/"+TARGET+"/")
        if "/git/commits/" in path:return {"sha":COMMIT,"tree":{"sha":TREE}}
        if "/git/trees/" in path:return {"sha":TREE,"truncated":False,"tree":[{"path":name,"mode":"100644","type":"blob","sha":hashlib.sha1(raw).hexdigest()} for name,raw in self.data.items()]}
        if "/git/blobs/" in path:
            sha=path.rsplit("/",1)[-1]
            raw=next(v for v in self.data.values() if hashlib.sha1(v).hexdigest()==sha)
            return {"sha":sha,"encoding":"base64","content":base64.b64encode(raw).decode(),"size":len(raw)}
        raise AssertionError(path)

class PrivateSmokeGuardTest(unittest.TestCase):
    def test_context_guard(self):
        guard(ROOT,"123","v1.0.0",COMMIT,ENV)
        for k,v in (("GITHUB_REPOSITORY","other/repo"),("GITHUB_REF","refs/heads/feature"),("GITHUB_ACTOR_ID","0"),("GITHUB_EVENT_NAME","push")):
            with self.assertRaises(ValueError):guard(ROOT,"123","v1.0.0",COMMIT,{**ENV,k:v})
        with self.assertRaises(ValueError):guard(ROOT,"123","v2.0.0",COMMIT,ENV)
    def test_exact_synthetic_source_required(self):
        c=FakeSource(); source_matches(c,COMMIT,FIXTURE)
        c.data["LICENSE"]=b"Private synthetic test fixture only."
        c.data["README.md"]=b"Test-only description."
        source_matches(c,COMMIT,FIXTURE)
        c.data["LICENSE"]=b"x"*(64*1024+1)
        with self.assertRaises(ValueError):source_matches(c,COMMIT,FIXTURE)
        c.data["LICENSE"]=b"Private synthetic test fixture only."
        c.data["src/home.json"]+=b" "
        with self.assertRaises(ValueError):source_matches(c,COMMIT,FIXTURE)
    def test_unknown_script_and_metadata_rejected(self):
        for mutation in ("script","metadata"):
            c=FakeSource()
            if mutation=="script":c.data["src/run.py"]=b"print(1)"
            else:c.data["theme.json"]=b"{}"
            with self.assertRaises(ValueError):source_matches(c,COMMIT,FIXTURE)
