import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from tools.registry_core import (RegistryError, authorize_registration, authorize_version,
                                 load_json, load_registry, validate, validate_project_for_request)

DEV = {"recordVersion":1,"githubUserId":"101","githubLogin":"developer-one","displayName":"个人作者",
       "status":"active","verifiedAt":"2026-12-29T12:00:00Z"}
OTHER = {"recordVersion":1,"githubUserId":"202","githubLogin":"other-dev","displayName":"其他作者",
         "status":"active","verifiedAt":"2026-12-29T12:00:00Z"}
THEME = {"recordVersion":1,"themeId":"community.example","kind":"community","repositoryId":"90001",
         "repositoryOwnerId":"550","repositoryFullName":"example-org/theme-example",
         "authorizedDeveloperIds":["101"],"status":"active","description":"示例主题"}
REQ = {"requestVersion":1,"themeId":"community.example","version":3,"displayVersion":"3.0.0",
       "repositoryId":"90001","repositoryFullName":"example-org/theme-example",
       "sourceTag":"v3.0.0","sourceCommit":"a"*40}
PROJECT = {"metadataVersion":1,"id":"community.example","name":"示例主题","author":"个人作者",
           "description":"示例主题说明","version":3,"displayVersion":"3.0.0","minAppVersionCode":8,
           "requiredCapabilities":["diary.dynamic.v1","layout.visual.v2"]}
REG = {"requestVersion":1,"githubUserId":"101","githubLogin":"developer-one","themeId":"new.example",
       "repositoryId":"90100","repositoryFullName":"example-org/theme-new","description":"新主题"}
OWNER={"id":550,"login":"example-org"}


class RegistryCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root/"developers").mkdir()
        (self.root/"themes").mkdir()
        self.write("developers/101.json", DEV)
        self.write("developers/202.json", OTHER)
        self.write("themes/community.example.json", THEME)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, obj):
        (self.root/name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")

    def authorize(self, **kw):
        args=dict(root=self.root,request=deepcopy(REQ),actor_id=101,actual_repo_id=90001,actual_owner=OWNER,
                  actual_commit="a"*40,current_user_has_write=True,actual_repo_full_name=THEME["repositoryFullName"],
                  actual_source_tag=REQ["sourceTag"])
        args.update(kw)
        return authorize_version(**args)

    def registration(self, **kw):
        args=dict(root=self.root,request=deepcopy(REG),actor_id="101",actual_repo_id=90100,
                  actual_owner=OWNER,current_user_has_write=True,actual_repo_full_name=REG["repositoryFullName"])
        args.update(kw)
        return authorize_registration(**args)

    def test_valid_schemas_and_real_org_owner_not_same_as_actor(self):
        for kind,obj in (("developer",DEV),("theme-registry",THEME),("version-request",REQ),
                         ("theme-project",PROJECT),("registration-request",REG)):
            self.assertEqual(obj,validate(kind,deepcopy(obj)))
        self.assertEqual(THEME,self.authorize())
        self.assertEqual(THEME,self.authorize(installed=[1,2]))
        self.assertEqual(PROJECT,validate_project_for_request(PROJECT,REQ,DEV,THEME))
        catalog=load_registry(self.root)
        self.assertEqual(set(catalog.developers),{"101","202"})
        self.assertEqual(catalog.themes[THEME["themeId"]],THEME)

    def test_registration_proposal_no_mutation(self):
        record=self.registration()
        self.assertEqual(record["repositoryOwnerId"],"550")
        self.assertEqual(record["authorizedDeveloperIds"],["101"])
        self.assertEqual(record["kind"],"community")
        self.assertFalse((self.root/"themes/new.example.json").exists())

    def test_no_self_claim_or_wrong_numeric_actor(self):
        for actor in [202,"202","999",True,101.0,"0101",None]:
            with self.subTest(actor=actor),self.assertRaises(RegistryError):
                self.authorize(actor_id=actor)
        for status in ["suspended","revoked"]:
            d={**DEV,"status":status};self.write("developers/101.json",d)
            with self.assertRaises(RegistryError):self.authorize()
            with self.assertRaises(RegistryError):self.registration()
        self.write("developers/101.json",DEV)

    def test_write_must_be_real_boolean_true(self):
        for value in [False,None,1,"true","write",{}]:
            with self.subTest(value=value),self.assertRaises(RegistryError):
                self.authorize(current_user_has_write=value)
            with self.assertRaises(RegistryError):
                self.registration(current_user_has_write=value)

    def test_transfer_rename_and_conflicting_repository_identity(self):
        bad=[
            {"actual_repo_id":90002},
            {"actual_owner":{"id":"551","login":"example-org"}},
            {"actual_owner":{"id":550,"login":"another-org"}},
            {"actual_owner":550},
            {"actual_repo_full_name":"example-org/renamed"},
            {"actual_repo_full_name":"Example-Org/theme-example"},
        ]
        for update in bad:
            with self.subTest(update=update),self.assertRaises(RegistryError):self.authorize(**update)
        # A request/actual current name can agree but still lack a matching registration update.
        renamed={**REQ,"repositoryFullName":"example-org/renamed"}
        with self.assertRaises(RegistryError):
            self.authorize(request=renamed,actual_repo_full_name=renamed["repositoryFullName"])

    def test_tag_and_commit_binding(self):
        for tag in ["v2.0.0","v3.0.0.lock","a/../v3","v3//test","v3/","v3 ",".hidden","v3\n"]:
            with self.subTest(tag=tag),self.assertRaises(RegistryError):self.authorize(actual_source_tag=tag)
        for commit in ["b"*40,"a"*7,"A"*40,"a"*40+"\n",""]:
            with self.subTest(commit=commit),self.assertRaises(RegistryError):self.authorize(actual_commit=commit)
        for tag in ["..","v3..4","v3.lock","v3/.hidden","v3//x"]:
            with self.assertRaises(RegistryError):validate("version-request",{**REQ,"sourceTag":tag})

    def test_monotonic_and_theme_status(self):
        for known in [[3],[4],{"community.example":[3]},[True],[2.0],"2"]:
            with self.subTest(known=known),self.assertRaises(RegistryError):self.authorize(installed=known)
        for status in ["suspended","revoked"]:
            self.write("themes/community.example.json",{**THEME,"status":status})
            with self.assertRaises(RegistryError):self.authorize()

    def test_community_namespace_and_registration_identity(self):
        for bad in [{**REG,"themeId":"justdid.new"},{**REG,"themeId":"builtin.new"},
                    {**REG,"githubUserId":"202"},{**REG,"githubLogin":"other-dev"},
                    {**REG,"themeId":THEME["themeId"]},
                    {**REG,"repositoryId":"90001","repositoryFullName":THEME["repositoryFullName"]}]:
            with self.subTest(bad=bad),self.assertRaises(RegistryError):
                self.registration(request=bad,actual_repo_id=int(bad["repositoryId"]),
                                  actual_repo_full_name=bad["repositoryFullName"])
        for key,value in [("themeId","justdid.new"),("themeId","builtin.new")]:
            with self.assertRaises(RegistryError):validate("theme-registry",{**THEME,key:value})

    def test_project_metadata_mapping_and_caps(self):
        bad=[
            {"id":"other.example"},{"version":2},{"displayVersion":"2.0.0"},{"author":"未登记"},
            {"minAppVersionCode":7},{"requiredCapabilities":[]},{"requiredCapabilities":["diary.dynamic.v1","unknown"]},
            {"requiredCapabilities":["diary.dynamic.v1","assets.variant.v1"]},
            {"requiredCapabilities":["diary.dynamic.v1","diary.dynamic.v1"]},
            {"metadataVersion":True},{"metadataVersion":1.0},{"version":3.0},{"name":" "},
        ]
        for mod in bad:
            with self.subTest(mod=mod),self.assertRaises(RegistryError):
                validate_project_for_request({**PROJECT,**mod},REQ,DEV,THEME)
        good={**PROJECT,"requiredCapabilities":["diary.dynamic.v1","assets.variant.v1","assets.local.v1","layout.visual.v2"]}
        self.assertEqual(good,validate_project_for_request(good,REQ,DEV,THEME))
        official={**THEME,"themeId":"justdid.example","kind":"official"}
        req={**REQ,"themeId":"justdid.example"}
        for author in ("JustDid",DEV["displayName"]):
            project={**PROJECT,"id":"justdid.example","author":author}
            self.assertEqual(project,validate_project_for_request(project,req,DEV,official))

    def test_strict_fields_and_schema_types(self):
        for kind,obj in (("developer",DEV),("theme-registry",THEME),("version-request",REQ),
                         ("theme-project",PROJECT),("registration-request",REG)):
            for field in obj:
                with self.subTest(kind=kind,field=field),self.assertRaises(RegistryError):
                    validate(kind,{k:v for k,v in obj.items() if k!=field})
            with self.assertRaises(RegistryError):validate(kind,{**obj,"authority":True})
        for key,value in [("githubUserId","0101"),("githubUserId",101),("githubLogin","evil/name"),
                          ("verifiedAt","2026-12-29"),("displayName","恶意\u202e名字")]:
            with self.assertRaises(RegistryError):validate("developer",{**DEV,key:value})

    def test_filename_cross_record_and_repository_uniqueness(self):
        self.write("developers/999.json",DEV)
        with self.assertRaises(RegistryError):load_registry(self.root)
        (self.root/"developers/999.json").unlink()
        self.write("developers/999.json",{**OTHER,"githubUserId":"999"})
        with self.assertRaises(RegistryError):load_registry(self.root)
        (self.root/"developers/999.json").unlink()
        self.write("themes/other.example.json",{**THEME,"themeId":"other.example"})
        with self.assertRaises(RegistryError):load_registry(self.root)
        (self.root/"themes/other.example.json").unlink()
        self.write("themes/community.example.json",{**THEME,"authorizedDeveloperIds":["999"]})
        with self.assertRaises(RegistryError):load_registry(self.root)

    def test_strict_utf8_duplicate_bom_budget_control(self):
        p=self.root/"unsafe.json"
        examples=[b'{"id":"a","id":"b"}',b'{"x":{"a":1,"a":2}}',b'\xef\xbb\xbf{}',
                  b'{"x":"\xff"}',b'{"x":NaN}',b'{"x":1.0}',b'{"x":"\\ud800"}',
                  b'{"x":"\\u0000"}',b'{"x":"\\u202e"}',b'[]',
                  b'{"x":'+b'['*40+b'0'+b']'*40+b'}',
                  b'{"x":"'+b'a'*(256*1024)+b'"}']
        for raw in examples:
            p.write_bytes(raw)
            with self.subTest(raw=raw[:50]),self.assertRaises(RegistryError):load_json(p)
        p.write_bytes(json.dumps(DEV,ensure_ascii=False).encode("utf8"))
        self.assertEqual(DEV,load_json(p))


if __name__ == "__main__":
    unittest.main()
