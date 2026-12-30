import base64, io, json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa, padding

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import github_client as gh
import publisher as pub
import package_pipeline as pp

COMMIT="1"*40
REPO="owner/test"

class FakeAPI:
    def __init__(self,private=True):
        self.private=private;self.release=None;self.assets={};self.calls=[];self.tag=COMMIT
        self.fail_next_upload=False;self.immutable=False;self.fail_public=False
    def json(self,method,path,body=None,*,headers=None):
        self.calls.append((method,path,body))
        p=urlsplit(path);parts=p.path.split("/");tail=p.path.removeprefix("/repos/"+REPO)
        if path.startswith("https://uploads.github.com"):
            if self.fail_next_upload:self.fail_next_upload=False;raise gh.APIError(503)
            name=parse_qs(p.query)["name"][0]
            if name in self.assets:raise gh.APIError(422)
            asset={"id":100+len(self.assets),"name":name,"size":len(body),"state":"uploaded"}
            self.assets[name]=(asset,body);return dict(asset)
        if tail=="":return {"id":123,"full_name":REPO,"private":self.private}
        if tail.startswith("/git/ref/tags/"):return {"ref":"refs/tags/v1.0.0","object":{"type":"commit","sha":self.tag}}
        if tail=="/releases":
            if method=="GET":return [dict(self.release)] if self.release else []
            self.release={"id":9,"tag_name":body["tag_name"],"draft":True,"prerelease":False,"immutable":False}
            return dict(self.release)
        if tail=="/releases/9":
            if method=="PATCH":
                self.release["draft"]=False;self.release["immutable"]=self.immutable
            return dict(self.release)
        if tail=="/releases/9/assets":return [dict(a) for a,b in self.assets.values()]
        raise AssertionError((method,path,body))
    def bytes(self,method,path,body=None,*,headers=None):
        self.calls.append((method,path,body))
        if path.startswith("https://github.com/"):
            if self.fail_public:raise gh.APIError(404)
            return self.assets[path.rsplit("/",1)[-1]][1]
        aid=int(path.rsplit("/",1)[-1]);return next(b for a,b in self.assets.values() if a["id"]==aid)

class PublisherTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);r=Path(temp.name)
        self.key=r/"test.der";self.package=r/"sample.jdtheme"
        key=ec.generate_private_key(ec.SECP256R1());self.key.write_bytes(key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))
        t={"id":"fixture.sample","name":"Sample","author":"Tester","version":1,"displayVersion":"1.0.0","minAppVersionCode":8,"requiredCapabilities":["diary.dynamic.v1"]}
        data={"home.json":b"{}","global.json":b"{}"}
        raw=pp.build_manifest({"theme":t},data,"test-1")
        signature=key.sign(raw,ec.ECDSA(hashes.SHA256()))
        self.package.write_bytes(pp.archive_bytes({**data,"manifest.json":raw,"manifest.sig":signature}))
        self.sha=pp.digest(self.package.read_bytes());self.api=FakeAPI()
    def run_publish(self,**kw):
        args=dict(public_key=self.key,key_id="test-1",test_private=True);args.update(kw)
        return pub.publish_exact(self.api,REPO,123,"v1.0.0",COMMIT,self.package,self.sha,**args)
    def test_private_real_signature_and_retry(self):
        r=self.run_publish();self.assertFalse(r["publicVerified"]);self.assertTrue(r["testPrivate"]);self.assertEqual(r["assetId"],100)
        self.assertEqual(r["packageSha256"],self.sha);self.assertEqual(r["requestId"],"fixture.sample@1")
        start=len(self.api.calls);again=self.run_publish();self.assertEqual(r,again)
        self.assertFalse(any(m in ("POST","PATCH","DELETE") for m,p,b in self.api.calls[start:]))
    def test_partial_draft_then_retry(self):
        self.api.fail_next_upload=True
        with self.assertRaises(gh.APIError):self.run_publish()
        self.assertTrue(self.api.release["draft"])
        self.assertFalse(self.run_publish()["draft"])
    def test_conflicting_asset_no_overwrite(self):
        self.run_publish();name=next(iter(self.api.assets));a,b=self.api.assets[name]
        self.api.assets[name]=(a,b"x"*len(b))
        start=len(self.api.calls)
        with self.assertRaises(ValueError):self.run_publish()
        self.assertFalse(any(m in ("POST","PATCH","DELETE") for m,p,b in self.api.calls[start:]))
    def test_wrong_tag_and_repo_visibility(self):
        self.api.tag="2"*40
        with self.assertRaises(ValueError):self.run_publish()
        self.assertIsNone(self.api.release)
        self.api.tag=COMMIT;self.api.private=False
        with self.assertRaises(ValueError):self.run_publish()
    def test_signature_or_hash_invalid_before_API(self):
        self.package.write_bytes(self.package.read_bytes()+b"altered")
        with self.assertRaises(ValueError):self.run_publish()
        self.assertEqual(self.api.calls,[])
    def test_public_flow_requires_anonymous_download(self):
        self.api=FakeAPI(private=False);self.api.immutable=True
        # Mock only official key verification because no official signing key is available.
        data=self.package.read_bytes();manifest={"id":"fixture.sample","version":1,"displayVersion":"1.0.0"}
        with patch.object(pub,"_snapshot_package",return_value=(data,manifest)):
            report=self.run_publish(key_id="official-1",test_private=False,public_client=self.api,before_public=lambda:None)
            self.assertTrue(report["publicVerified"]);self.assertTrue(report["immutable"])
            self.api.fail_public=True
            with self.assertRaises(gh.APIError):self.run_publish(key_id="official-1",test_private=False,public_client=self.api,before_public=lambda:None)
    def test_revocation_before_public_leaves_draft(self):
        def revoked():raise ValueError("authorization revoked")
        with self.assertRaises(ValueError):self.run_publish(before_public=revoked)
        self.assertTrue(self.api.release["draft"]);self.assertEqual(len(self.api.assets),2)
        self.assertFalse(any(m=="PATCH" for m,p,b in self.api.calls))
    def test_revocation_before_first_side_effect(self):
        def revoked():raise ValueError("authorization revoked")
        with self.assertRaises(ValueError):self.run_publish(before_side_effect=revoked)
        self.assertIsNone(self.api.release)
    def test_annotated_tag_peel(self):
        class Annotated:
            def json(self,m,p):
                if "/git/ref/" in p:return {"ref":"refs/tags/v1.0.0","object":{"type":"tag","sha":"a"*40}}
                return {"sha":"a"*40,"object":{"type":"commit","sha":COMMIT}}
        self.assertEqual(pub.resolve_tag(Annotated(),REPO,"v1.0.0"),COMMIT)

class Response(io.BytesIO):
    def __init__(self,status,raw=b"",headers=None):
        super().__init__(raw);self.status=status;self.headers=headers or {}
    def getcode(self):return self.status

class TransportTest(unittest.TestCase):
    def test_redirect_strips_auth_and_refuses_evil(self):
        class Opener:
            def __init__(self,domain):self.calls=[];self.domain=domain
            def open(self,req,timeout):
                self.calls.append(req)
                if len(self.calls)==1:return Response(302,headers={"Location":"https://"+self.domain+"/file?secret-url=1"})
                return Response(200,b"payload")
        o=Opener("release-assets.githubusercontent.com")
        c=gh.GitHubClient("secret-token",opener=o)
        self.assertEqual(c.bytes("GET","/repos/owner/repo/releases/assets/5"),b"payload")
        self.assertEqual(o.calls[0].get_header("Authorization"),"Bearer secret-token")
        self.assertIsNone(o.calls[1].get_header("Authorization"))
        self.assertIsNone(o.calls[1].get_header("X-github-api-version"))
        o=Opener("evil.example")
        with self.assertRaises(gh.APIError) as err:gh.GitHubClient("secret-token",opener=o).bytes("GET","/x")
        self.assertEqual(err.exception.status,302);self.assertNotIn("secret",str(err.exception));self.assertEqual(len(o.calls),1)
    def test_untrusted_origin_and_non_200_download(self):
        with self.assertRaises(ValueError):gh.GitHubClient("secret").bytes("GET","https://github.com/a")
        class Opener:
            def open(self,req,timeout):return Response(206,b"partial")
        with self.assertRaises(gh.APIError):gh.GitHubClient(opener=Opener()).bytes("GET","https://github.com/a")
    def test_status_and_no_secret_response(self):
        class Opener:
            def open(self,req,timeout):return Response(403,b"secret-token")
        with self.assertRaises(gh.APIError) as err:gh.GitHubClient("secret-token",opener=Opener()).json("GET","/x")
        self.assertEqual(err.exception.status,403);self.assertNotIn("secret-token",str(err.exception))
    def test_installation_scope_and_revoke(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"app.pem";key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
            p.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
            jwt=gh.app_jwt("testclient",p,now=123456)
            h,b,s=jwt.split(".");decode=lambda v:base64.urlsafe_b64decode(v+"="*((-len(v))%4))
            key.public_key().verify(decode(s),(h+"."+b).encode(),padding.PKCS1v15(),hashes.SHA256())
            self.assertEqual(json.loads(decode(b)),{"iat":123396,"exp":123996,"iss":"testclient"})
            class MockClient:
                clients=[];bad=False
                def __init__(self,token=None):self._token=token;self.calls=[];self.revoked=False;self.clients.append(self)
                def json(self,m,p,body=None):
                    self.calls.append((m,p,body))
                    if p.endswith("/installation"):return {"id":12}
                    if p.endswith("/access_tokens"):return {"token":"install-secret","permissions":{"contents":"write","metadata":"read"}}
                    return {"total_count":2 if self.bad else 1,"repositories":[{"id":123,"full_name":REPO}]}
                def revoke(self):self.revoked=True;self._token=None
            with patch.object(gh,"GitHubClient",MockClient):
                c=gh.app_installation_client("testclient",p,REPO,123)
                self.assertEqual(MockClient.clients[0].calls[1][2],{"repository_ids":[123],"permissions":{"contents":"write"}})
                c.revoke();self.assertTrue(c.revoked)
                MockClient.bad=True
                with self.assertRaises(ValueError):gh.app_installation_client("testclient",p,REPO,123)
                self.assertTrue(MockClient.clients[-1].revoked)

if __name__=="__main__":unittest.main()
