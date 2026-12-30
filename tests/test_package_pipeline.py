import base64, copy, json, sys, tempfile, unittest, zipfile
from pathlib import Path
from types import SimpleNamespace
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import package_pipeline as pp
from theme_pack import verify_archive

class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.src=self.root/"src";self.src.mkdir()
        (self.src/"global.json").write_text("{}",encoding="utf-8")
        (self.src/"home.json").write_text("{}",encoding="utf-8")
        self.request={"requestVersion":1,"requestId":"fixture.sample@1","repositoryId":"123","sourceRepository":"owner/repo","sourceTag":"v1.0.0","sourceCommit":"1"*40,"approvedRegistryCommit":"2"*40,"toolCommit":"3"*40,"theme":{"metadataVersion":1,"id":"fixture.sample","name":"Theme","author":"Fixture","description":"A test fixture","version":1,"displayVersion":"1.0.0","minAppVersionCode":8,"requiredCapabilities":["diary.dynamic.v1"]}}
        self.req=self.root/"request.json";self.req.write_bytes(pp.canonical(self.request))
        self.prepared=self.root/"prepared.zip";self.receipt=self.root/"receipt.json";self.gate=self.root/"gate.jdtheme"
        self.approval=self.root/"protected-approval.json";self.out=self.root/"signed.jdtheme";self.signed_receipt=self.root/"signed.json"
        key=ec.generate_private_key(ec.SECP256R1())
        self.private=self.root/"test.pem";self.public=self.root/"test.der"
        self.private.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        self.public.write_bytes(key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))
    def prepare(self,key="test-1"):
        pp.prepare(SimpleNamespace(src=self.src,request=self.req,out=self.prepared,metadata=self.receipt,android_gate_out=self.gate,key_id=key))
        self.approval.write_bytes(self.receipt.read_bytes())
    def sign(self,**kw):
        args=dict(prepared=self.prepared,receipt=self.receipt,approval=self.approval,private_key=self.private,public_key=self.public,out=self.out,metadata=self.signed_receipt,key_id="test-1");args.update(kw)
        pp.sign(SimpleNamespace(**args))
    def members(self,path):
        with zipfile.ZipFile(path) as z:return {n:z.read(n) for n in z.namelist()}
    def test_sign_and_gate_payload_exact(self):
        self.prepare();self.sign()
        signed=self.members(self.out);prepared=self.members(self.prepared);gate=self.members(self.gate)
        self.assertEqual(signed.pop("manifest.sig")!=b"",True)
        self.assertEqual(signed,prepared)
        g=json.loads(gate.pop("manifest.json"));m=json.loads(prepared.pop("manifest.json"))
        self.assertEqual(g.pop("keyId"),"unsigned-personal");self.assertEqual(m.pop("keyId"),"test-1")
        self.assertEqual(g,m);self.assertEqual(gate,prepared)
        self.assertEqual(verify_archive(self.out,self.public,"test-1")["id"],"fixture.sample")
        self.assertEqual(json.loads(self.signed_receipt.read_bytes())["packageSha256"],pp.digest(self.out.read_bytes()))
    def test_same_output_retry_no_overwrite(self):
        self.prepare();self.sign();before=self.out.read_bytes();meta=self.signed_receipt.read_bytes()
        with self.assertRaises(ValueError):self.sign()
        self.assertEqual(self.out.read_bytes(),before);self.assertEqual(self.signed_receipt.read_bytes(),meta)
    def test_artifact_receipt_changed(self):
        self.prepare();r=json.loads(self.receipt.read_bytes());r["request"]["sourceCommit"]="9"*40
        self.receipt.write_bytes(pp.canonical(r))
        with self.assertRaises(ValueError):self.sign(private_key=self.root/"not-opened.pem")
        self.assertFalse(self.out.exists())
    def test_prepared_altered(self):
        self.prepare();self.prepared.write_bytes(self.prepared.read_bytes()+b"hidden")
        with self.assertRaises(ValueError):self.sign()
    def test_unapproved_metadata(self):
        self.prepare();r=json.loads(self.receipt.read_bytes());r["request"]["repositoryId"]="999"
        raw=pp.canonical(r);self.receipt.write_bytes(raw);self.approval.write_bytes(raw)
        with self.assertRaises(ValueError):self.sign()
    def test_payload_closure_even_if_approval_digest_updated(self):
        self.prepare();members=self.members(self.prepared);members["assets/extra.png"]=bytes.fromhex("89504e470d0a1a0a")
        b=pp.archive_bytes(members);self.prepared.write_bytes(b)
        r=json.loads(self.receipt.read_bytes());r["preparedSha256"]=pp.digest(b)
        raw=pp.canonical(r);self.receipt.write_bytes(raw);self.approval.write_bytes(raw)
        with self.assertRaises(ValueError):self.sign()
    def test_hash_binding_even_if_approval_digest_updated(self):
        self.prepare();members=self.members(self.prepared);members["home.json"]=b'{"changed":true}'
        b=pp.archive_bytes(members);self.prepared.write_bytes(b)
        r=json.loads(self.receipt.read_bytes());r["preparedSha256"]=pp.digest(b)
        raw=pp.canonical(r);self.receipt.write_bytes(raw);self.approval.write_bytes(raw)
        with self.assertRaises(ValueError):self.sign()
    def test_official_pin_and_test_mode_separation(self):
        self.prepare("official-1")
        with self.assertRaises(ValueError):self.sign()
        with self.assertRaises(ValueError):self.sign(key_id="official-1")
        self.assertFalse(self.out.exists())
    def test_private_mismatch(self):
        self.prepare();other=ec.generate_private_key(ec.SECP256R1())
        self.private.write_bytes(other.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        with self.assertRaises(ValueError):self.sign()
    def test_unexpected_request_fields_or_bad_source(self):
        for key,value in (("sourceRepository","../x"),("verification","official"),("sourceCommit","abc")):
            r=copy.deepcopy(self.request);r[key]=value;self.req.write_bytes(pp.canonical(r))
            with self.assertRaises(ValueError):self.prepare()
    def test_source_path_and_extra_file_rejected(self):
        (self.src/"run.py").write_text("bad",encoding="utf-8")
        with self.assertRaises(ValueError):self.prepare()
    def test_tool_receipt_mismatch(self):
        self.prepare();r=json.loads(self.receipt.read_bytes());r["toolSha256"]["theme_pack.py"]="0"*64
        raw=pp.canonical(r);self.receipt.write_bytes(raw);self.approval.write_bytes(raw)
        with self.assertRaises(ValueError):self.sign()
    def test_approval_cannot_be_artifact_path(self):
        self.prepare()
        with self.assertRaises(ValueError):self.sign(approval=self.receipt)
    def test_approval_required(self):
        self.prepare();self.approval.unlink()
        with self.assertRaises(FileNotFoundError):self.sign()

if __name__=="__main__":unittest.main()
