"""Opt-in GitHub App smoke against one dedicated private repository only.

One fresh v1.0.0 private tag required. No production trust or catalog writes.
Within one invocation the same signed bytes are re-published to test idempotence.
"""
import argparse
import base64
import json
import os
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from github_client import app_installation_client, repo_path
from package_pipeline import canonical, digest, prepare, sign
from publisher import publish_exact, resolve_tag, _repository, _lookup_release

REGISTRY="just-did/just-did-theme-registry"
TARGET="just-did/just-did-theme-publisher-test"

def need(ok,message):
    if not ok: raise ValueError(message)

def guard(root, repo_id, tag, commit, env):
    need(env.get("GITHUB_ACTIONS")=="true" and env.get("GITHUB_REPOSITORY")==REGISTRY and
         env.get("GITHUB_REF")=="refs/heads/main" and env.get("GITHUB_EVENT_NAME")=="workflow_dispatch",
         "smoke requires manually dispatched trusted registry main")
    policy=json.loads((root/"policy.json").read_text(encoding="utf8"))
    need(policy["registryRepository"]==REGISTRY and env.get("GITHUB_ACTOR_ID") in policy["maintainerIds"],"maintainer required")
    need(re.fullmatch("[1-9][0-9]{0,19}",repo_id),"exact private repository ID required")
    need(tag=="v1.0.0","use the exact fresh private test tag v1.0.0")
    for sha in (commit,env.get("GITHUB_SHA","")):
        need(re.fullmatch("[0-9a-f]{40}",sha),"exact commit required")

THEME={"metadataVersion":1,"id":"fixture.publisher-smoke","name":"Private publisher smoke",
       "author":"JustDid test","description":"Synthetic isolated test only",
       "version":1,"displayVersion":"1.0.0","minAppVersionCode":8,
       "requiredCapabilities":["diary.dynamic.v1"]}
FILES=("global.json","home.json","diary/day-header.json","diary/entry.json")

def source_matches(client,commit,fixture):
    # Inspect the approved commit, not a mutable branch, and never execute remote files.
    path=repo_path(TARGET)
    metadata=client.json("GET",path+"/git/commits/"+commit)
    need(metadata.get("sha")==commit,"private source commit mismatch")
    tree=metadata.get("tree",{}).get("sha","")
    need(re.fullmatch("[0-9a-f]{40}",tree),"invalid source tree")
    data=client.json("GET",path+"/git/trees/"+tree+"?recursive=1")
    need(data.get("sha")==tree and data.get("truncated") is False,"incomplete source tree")
    entries=data.get("tree")
    need(isinstance(entries,list) and len(entries)<=16,"unexpected private test source tree")
    paths={"src/"+name for name in FILES}
    allowed=paths|{"src","src/diary","theme.json","README.md","LICENSE"}
    need(len({v.get("path") for v in entries})==len(entries) and all(v.get("path") in allowed for v in entries),"unexpected private test source path")
    def read(name):
        item=next((v for v in entries if v.get("path")==name),None)
        need(item is not None and item.get("type")=="blob" and item.get("mode")=="100644","unexpected private source file")
        blob=client.json("GET",path+"/git/blobs/"+item["sha"])
        need(blob.get("sha")==item["sha"] and blob.get("encoding")=="base64","invalid private source blob")
        raw=base64.b64decode("".join(blob["content"].split()),validate=True)
        need(len(raw)<=1024*1024 and blob["size"]==len(raw),"invalid private source size")
        return raw
    for optional in ("README.md","LICENSE"):
        if any(v.get("path")==optional for v in entries):
            need(len(read(optional))<=64*1024,"private test documentation exceeds limit")
    need(json.loads(read("theme.json"))==THEME,"private test metadata mismatch")
    for name in FILES:
        need(read("src/"+name)==(fixture/name).read_bytes(),"private test fixture changed")

def run(a):
    root=a.root.resolve(); guard(root,a.repository_id,a.tag,a.commit,os.environ)
    fixture=root/"tests/fixtures/android-candidate/src"
    need(fixture.is_dir(),"missing trusted synthetic fixture")
    client=app_installation_client(a.app_client_id,a.app_private_key,TARGET,a.repository_id,contents="write")
    try:
        _repository(client,TARGET,a.repository_id,True)
        need(resolve_tag(client,TARGET,a.tag)==a.commit,"private tag moved")
        source_matches(client,a.commit,fixture)
        # Each run has a random test key: never sign over an existing remote release.
        need(_lookup_release(client,repo_path(TARGET),a.tag) is None,"choose a fresh test tag; will not overwrite")
        with tempfile.TemporaryDirectory(prefix="registry-test-publisher-") as tmp:
            d=Path(tmp)
            request={"requestVersion":1,"requestId":"fixture.publisher-smoke@1",
                     "repositoryId":a.repository_id,"sourceRepository":TARGET,
                     "sourceTag":a.tag,"sourceCommit":a.commit,
                     "approvedRegistryCommit":os.environ["GITHUB_SHA"],"toolCommit":os.environ["GITHUB_SHA"],
                     "theme":THEME}
            req=d/"request.json"; req.write_bytes(canonical(request))
            key=ec.generate_private_key(ec.SECP256R1())
            prv=d/"test.pem"; pub=d/"test.der"
            prv.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
            os.chmod(prv,0o600)
            pub.write_bytes(key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))
            prepared=d/"prepared.zip"; receipt=d/"receipt.json"; approval=d/"approval.json"; package=d/"signed.jdtheme"; signed=d/"signed.json"
            prepare(SimpleNamespace(src=fixture,request=req,out=prepared,metadata=receipt,android_gate_out=None,key_id="test-1"))
            approval.write_bytes(receipt.read_bytes())
            sign(SimpleNamespace(prepared=prepared,receipt=receipt,approval=approval,private_key=prv,public_key=pub,out=package,metadata=signed,key_id="test-1"))
            sha=digest(package.read_bytes())
            def identity_check():
                _repository(client,TARGET,a.repository_id,True)
                need(resolve_tag(client,TARGET,a.tag)==a.commit,"private tag changed")
            def publish():
                return publish_exact(client,TARGET,a.repository_id,a.tag,a.commit,package,sha,public_key=pub,
                                     key_id="test-1",test_private=True,before_side_effect=identity_check)
            first=publish(); second=publish()
            need(first==second and first["packageSha256"]==sha and first["keyId"]=="test-1"
                 and first["publicVerified"] is False and first["testPrivate"] is True,"private smoke integrity/idempotence failed")
            report={"status":"passed","idempotent":True,"target":TARGET,"sourceTag":a.tag,"sourceCommit":a.commit,"result":first}
            a.report.write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
    finally:
        client.revoke()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("root","report","app-private-key"):
        parser.add_argument("--"+name,required=True,type=Path)
    for name in ("repository-id","tag","commit","app-client-id"):
        parser.add_argument("--"+name,required=True)
    args=parser.parse_args()
    try:
        run(args)
        print("Private test publication and exact-byte idempotence verified; no public catalogue")
        return 0
    except Exception as exc:
        # Do not log secret-related upstream response body or credential text.
        print("Private publisher smoke rejected:",type(exc).__name__)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
