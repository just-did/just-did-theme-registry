import json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch, Mock
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
import production_readiness as pr

HEAD="a"*40
CLIENT="configuredClient"
def context_env():
    return {"GITHUB_ACTIONS":"true","GITHUB_EVENT_NAME":"workflow_dispatch","GITHUB_REPOSITORY":pr.REGISTRY,
            "GITHUB_REPOSITORY_ID":pr.REGISTRY_ID,"GITHUB_REPOSITORY_OWNER":pr.OWNER,"GITHUB_REPOSITORY_OWNER_ID":pr.OWNER_ID,
            "GITHUB_REF":"refs/heads/main","GITHUB_REF_PROTECTED":"true","GITHUB_WORKFLOW_REF":pr.WORKFLOW_REF,
            "GITHUB_ACTOR":"maintainer","GITHUB_ACTOR_ID":"34212276","GITHUB_TRIGGERING_ACTOR":"maintainer","GITHUB_SHA":HEAD}

def app_info():
    return {"id":1234,"client_id":CLIENT,"slug":pr.APP_SLUG,"name":pr.APP_NAME,
        "owner":{"login":pr.OWNER,"id":int(pr.OWNER_ID),"type":"Organization"},
        "permissions":{"contents":"write","metadata":"read"},"events":[],"public":True,
        "description":"untrusted text not included in report"}

def key_bytes(key):
    return key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())

class ReadinessTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/"policy.json").write_bytes((ROOT/"policy.json").read_bytes())
        self.context=lambda root:pr.validate_context(root,env=context_env(),head_reader=lambda _:HEAD)

    def test_context_and_production_flag_unchanged(self):
        policy=self.root/"policy.json";d=json.loads(policy.read_bytes());d["productionEnabled"]=False;policy.write_text(json.dumps(d),encoding="utf-8");before=policy.read_bytes()
        self.assertFalse(self.context(self.root)["productionEnabled"])
        d=json.loads(before);d["productionEnabled"]=True;policy.write_text(json.dumps(d),encoding="utf-8")
        self.assertTrue(self.context(self.root)["productionEnabled"])
        self.assertTrue(json.loads(policy.read_bytes())["productionEnabled"])

    def test_context_strict(self):
        for k,v in (("GITHUB_ACTIONS","false"),("GITHUB_EVENT_NAME","push"),("GITHUB_REPOSITORY","owner/fork"),
                    ("GITHUB_REPOSITORY_ID","999"),("GITHUB_REPOSITORY_OWNER_ID","999"),("GITHUB_REF","refs/heads/feature"),
                    ("GITHUB_REF_PROTECTED","false"),("GITHUB_WORKFLOW_REF","another"),("GITHUB_ACTOR_ID","999"),
                    ("GITHUB_TRIGGERING_ACTOR","other"),("GITHUB_SHA","b"*40)):
            with self.subTest(k=k):
                env=context_env();env[k]=v
                with self.assertRaises(pr.ReadinessError):pr.validate_context(self.root,env=env,head_reader=lambda _:HEAD)

    def test_invalid_context_prevents_key_or_jwt_access(self):
        bad=Mock(side_effect=pr.ReadinessError("bad context"));jwt=Mock();key=Mock()
        with self.assertRaises(pr.ReadinessError):pr.check_app(self.root,CLIENT,"not-read",context_reader=bad,jwt_factory=jwt)
        with self.assertRaises(pr.ReadinessError):pr.check_signing(self.root,"not-read",context_reader=bad,key_reader=key)
        jwt.assert_not_called();key.assert_not_called()

    def test_app_exact_get_only_with_real_ephemeral_rsa_jwt(self):
        rsa_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        pem=self.root/"test-rsa.pem";pem.write_bytes(key_bytes(rsa_key))
        client=Mock();client.json.return_value=app_info();factory=Mock(return_value=client)
        result=pr.check_app(self.root,CLIENT,pem,context_reader=self.context,client_factory=factory)
        client.json.assert_called_once_with("GET","/app")
        self.assertEqual(result["status"],"passed");self.assertFalse(result["installationRequired"]);self.assertFalse(result["installationTokenCreated"])
        self.assertEqual(len(factory.call_args.args[0].split(".")),3)
        self.assertNotIn("untrusted text",json.dumps(result));self.assertNotIn(json.dumps(CLIENT),json.dumps(result))

    def test_app_mismatch_and_excess_permission(self):
        cases=[
            {"id":True},{"client_id":"wrong"},{"slug":"justdid-theme-publisher-test"},{"name":"JustDid Theme Publisher Test"},
            {"owner":{"login":pr.OWNER,"id":111,"type":"Organization"}},
            {"owner":{"login":"other","id":int(pr.OWNER_ID),"type":"Organization"}},
            {"owner":{"login":pr.OWNER,"id":int(pr.OWNER_ID),"type":"User"}},
            {"permissions":{"contents":"write","metadata":"read","administration":"read"}},
            {"permissions":{"contents":"read","metadata":"read"}},{"events":["push"]},{"public":False},{"public":None}
        ]
        for change in cases:
            with self.subTest(change=change):
                d=app_info();d.update(change)
                with self.assertRaises(pr.ReadinessError):pr.validate_app_response(d,CLIENT)

    def test_absent_public_field_requires_confirmation(self):
        d=app_info();del d["public"];c=Mock();c.json.return_value=d
        result=pr.check_app(self.root,CLIENT,"not-read",context_reader=self.context,client_factory=lambda _:c,jwt_factory=lambda *_:"mock")
        self.assertEqual(result["status"],"requires-administrator-confirmation")
        self.assertEqual(result["publicInstallability"],"requires-administrator-confirmation")
        c.json.assert_called_once_with("GET","/app")

    def test_http_error_safe(self):
        c=Mock();c.json.side_effect=RuntimeError("jwt-secret-response")
        with self.assertRaises(pr.ReadinessError) as error:pr.check_app(self.root,CLIENT,"not-read",context_reader=self.context,client_factory=lambda _:c,jwt_factory=lambda *_:"secret")
        self.assertNotIn("secret",str(error.exception))

    def test_signing_der_exact_and_no_sign(self):
        key=ec.generate_private_key(ec.SECP256R1());der=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        tools=self.root/"tools";tools.mkdir();anchor=tools/"official-1.der";anchor.write_bytes(der)
        pem=self.root/"ephemeral.pem";pem.write_bytes(key_bytes(key))
        with patch.object(pr,"OFFICIAL_SHA256",pr.digest(der)):
            result=pr.check_signing(self.root,pem,context_reader=self.context)
            self.assertEqual(result["publicKeySha256"],pr.digest(der));self.assertFalse(result["themeSigned"])
            other=ec.generate_private_key(ec.SECP256R1())
            pem.write_bytes(key_bytes(other))
            with self.assertRaises(pr.ReadinessError):pr.check_signing(self.root,pem,context_reader=self.context)
            anchor.write_bytes(der+b"x")
            reader=Mock()
            with self.assertRaises(pr.ReadinessError):pr.check_signing(self.root,pem,context_reader=self.context,key_reader=reader)
            reader.assert_not_called()

    def test_actual_public_anchor_only(self):
        raw=(ROOT/"tools"/"official-1.der").read_bytes()
        self.assertEqual(pr.digest(raw),pr.OFFICIAL_SHA256)

    def test_report_atomic_no_overwrite(self):
        path=self.root/"report.json"
        pr.write_report(path,{"status":"passed"})
        with self.assertRaises(FileExistsError):pr.write_report(path,{"status":"changed"})
        self.assertEqual(json.loads(path.read_bytes()),{"status":"passed"})
        self.assertFalse(list(self.root.glob(".readiness-*.tmp")))

if __name__=="__main__":unittest.main()
