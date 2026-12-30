#!/usr/bin/env python3
"""Trusted entry point for registry PR gates, production control, state and publication."""
from __future__ import annotations
import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from registry_sources import *
from registry_core import RegistryError, authorize_registration, authorize_version
from registry_state import StateStore
from github_client import GitHubClient, APIError, app_installation_client
from publisher import publish_exact
from package_pipeline import parse_request, validate_bytes, tool_hashes
from android_validate import METHODS

TOOL_ROOT=Path(__file__).resolve().parent
OFFICIAL_PUBLIC=TOOL_ROOT/"official-1.der"
OFFICIAL_SHA="0ee1ba091628fe571870d228dc3da076855167bb2598e6ad3c967ca0ac43ae3c"

def save(path,obj):
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("xb") as f:
        f.write(canonical(obj))

def load_internal(path):
    b=Path(path).read_bytes()
    return parse_request(b),b

def check_repo_arg(repo):
    need(repo==REGISTRY,"command is restricted to the central official registry")
    return repo

def api_for_workflow():
    token=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    need(bool(token),"trusted workflow GitHub token absent")
    return GitHubClient(token)

def runtime(root,repo, *, require_enabled=True):
    """No local invocation can accidentally perform production writes."""
    check_repo_arg(repo)
    policy=read_policy(root)
    need(not require_enabled or policy["productionEnabled"] is True,"production disabled; administrator must finish all protected-environment and real acceptance gates")
    need(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("GITHUB_REPOSITORY")==repo and os.environ.get("GITHUB_REF")=="refs/heads/main","production invocation must use trusted central main workflow")
    need(os.environ.get("GITHUB_EVENT_NAME") in {"push","workflow_dispatch"},"unsupported production event")
    sha=checked_sha(os.environ.get("GITHUB_SHA"))
    actual=subprocess.run(["git","-C",str(root),"rev-parse","HEAD"],capture_output=True,check=True,text=True,timeout=10).stdout.strip()
    need(actual==sha,"trusted checkout differs from workflow commit")
    return policy,sha

def pr_preflight(a):
    repo=check_repo_arg(a.repo);api=api_for_workflow();policy=read_policy(a.root)
    p=pull(api,repo,a.pr);need(p.get("state")=="open","PR is not open")
    actor=id_string(p["user"]["id"])
    changes=pages(api,f"/repos/{repo}/pulls/{a.pr}/files",200)
    req_changes=[x for x in changes if type(x.get("filename")) is str and x["filename"].startswith("requests/")]
    if not req_changes:
        # Only maintainers may edit central code, policies or records. This is a read-only check;
        # actual code-review / CI and branch restrictions are separate.
        need(actor in policy["maintainerIds"] and current_permission(api,repo,p["user"]),"only trusted maintainers may modify registry controls")
        need(all(x.get("status")!="removed" for x in changes if str(x.get("filename","")).startswith(("developers/","themes/"))),"revoke records instead of deleting identity history")
        with tempfile.TemporaryDirectory(prefix="registry-maintainer-pr-") as tmp:
            root=Path(tmp)
            head=p["head"];head_repo=checked_repo(head["repo"]["full_name"]);head_sha=checked_sha(head["sha"])
            entries=tree(api,head_repo,head_sha)
            for item in changes:
                name=item.get("filename","")
                if not name.startswith(("developers/","themes/")):continue
                m=re.fullmatch(r"(developers|themes)/([A-Za-z0-9_.-]+)\.json",name)
                need(m is not None and name in entries and item.get("sha")==entries[name].get("sha"),"invalid registry record path/head")
                f=root/"data.json";f.write_bytes(blob(api,head_repo,entries[name],64*1024))
                obj=validate("developer" if m.group(1)=="developers" else "theme-registry",load_json(f))
                need(m.group(2)==obj["githubUserId" if m.group(1)=="developers" else "themeId"],"record path differs from identity")
        save(a.report,{"status":"passed","kind":"maintainer-change","approvalGranted":False,"pr":a.pr,"head":p["head"]["sha"],"actorId":actor})
        return
    with tempfile.TemporaryDirectory(prefix="registry-pr-") as tmp:
        d=Path(tmp)
        public=GitHubClient()
        path,obj,raw,kind=pr_request(api,repo,p,d/"request.json",public_api=public)
        target=repo_metadata(public,obj["repositoryFullName"],obj["repositoryId"])
        if kind=="registration":
            need(actor==obj["githubUserId"] and p["user"]["login"]==obj["githubLogin"],"registration identity differs from actual PR author")
            cat=load_registry(a.root)
            need(obj["themeId"] not in cat.themes,"theme ID previously registered; update through maintenance review")
        else:
            commit=tag_commit(public,target["full_name"],obj["sourceTag"])
            project,_=fixed_source(public,target["full_name"],commit,d/"src")
            static_version(a.root,obj,actor,target,commit,project)
        save(a.report,{"status":"passed","kind":kind,"approvalGranted":False,"liveAuthorization":"pending-maintainer-and-App-verification","pr":a.pr,"head":p["head"]["sha"],"actorId":actor,"sourceRequestSha256":sha256(raw),"requestPath":path})
        print("Read-only PR preflight passed; not an authorization or release")

def request_for_manual(api,repo,main_sha,key,policy,actor,tmp):
    path=request_path(key)
    # Use immutable file bytes on main and its history, then validate the actual merged PR.
    raw=read_blob_at(api,repo,main_sha,path,64*1024)
    commits=api.json("GET",f"/repos/{repo}/commits?path={quote(path,safe='')}&sha={main_sha}&per_page=40")
    need(type(commits) is list and len(commits)>0,"no request history on main")
    seen=set()
    for c in commits:
        cs=checked_sha(c.get("sha"))
        assoc=api.json("GET",f"/repos/{repo}/commits/{cs}/pulls")
        if type(assoc) is not list:continue
        for item in assoc:
            merged=item.get("merge_commit_sha")
            if type(merged) is not str or not SHA.fullmatch(merged) or merged in seen:continue
            seen.add(merged)
            try:
                pr=approved_pr(api,repo,merged,policy,actor_id=actor,manual=True)
                rp,obj,prraw,kind=pr_request(api,repo,pr,tmp,public_api=GitHubClient())
                if kind=="version" and rp==path and prraw==raw:
                    ancestor(api,repo,merged,main_sha)
                    return merged,pr,path,obj,raw
            except (GateError,RegistryError,APIError):
                continue
    raise GateError("no valid previously approved PR for exact request bytes")

def resolve_approved(a):
    repo=check_repo_arg(a.repo);policy,sha=runtime(a.root,repo);api=api_for_workflow()
    need(a.sha==sha and a.event==os.environ.get("GITHUB_EVENT_NAME"),"workflow identity mismatch")
    actor=id_string(a.actor)
    need(actor==id_string(os.environ.get("GITHUB_ACTOR_ID")),"workflow actor mismatch")
    need(current_main(api,repo)==sha,"main moved; retry explicitly on current trusted main")
    with tempfile.TemporaryDirectory(prefix="registry-resolve-") as t:
        tmp=Path(t)/"request.json"
        if a.event=="push":
            need(not a.request,"push event cannot supply an arbitrary request")
            approval=approved_pr(api,repo,sha,policy)
            path,obj,raw,kind=pr_request(api,repo,approval,tmp,public_api=GitHubClient())
            need(kind=="version","only approved version requests can trigger signing")
            need(read_blob_at(api,repo,sha,path,64*1024)==raw,"merged request bytes differ from approved head")
            approved_sha=sha
        else:
            need(actor in policy["maintainerIds"],"manual run requires trusted maintainer")
            approved_sha,approval,path,obj,raw=request_for_manual(api,repo,sha,a.request,policy,actor,tmp)
        public=GitHubClient()
        target=repo_metadata(public,obj["repositoryFullName"],obj["repositoryId"])
        commit=tag_commit(public,target["full_name"],obj["sourceTag"])
        project,_=fixed_source(public,target["full_name"],commit,a.source_dir)
        static_version(a.root,obj,approval["user"]["id"],target,commit,project)
        internal=dict(requestVersion=1,requestId=request_key(obj),repositoryId=obj["repositoryId"],sourceRepository=obj["repositoryFullName"],sourceTag=obj["sourceTag"],sourceCommit=commit,approvedRegistryCommit=approved_sha,toolCommit=sha,theme=project)
        # Reusing a frozen artifact after unrelated main changes must keep its
        # original request and tool binding; a changed signing tool stays blocked.
        existing,_=StateStore(api,repo).get(internal["requestId"])
        if existing is not None:
            need(existing["status"] in {"signed","published"},"uncertain signing lock; administrator recovery required, never re-sign")
            prior=existing["request"]
            need({**internal,"toolCommit":prior["toolCommit"]}==prior,"previous version binding differs")
            need(existing["receipt"].get("toolSha256")==tool_hashes(),"tooling changed since first signature; recover with original trusted tooling")
            internal=prior
        parse_request(canonical(internal))
        save(a.out,internal)
        print("Resolved approved fixed-source request:",internal["requestId"],"; live authorization still required")

def live_check(api, scoped, repo, internal):
    """Recheck central main/control data, PR approval, actual owner, tag and current collaborator role."""
    main=current_main(api,repo)
    ancestor(api,repo,internal["approvedRegistryCommit"],main)
    with tempfile.TemporaryDirectory(prefix="registry-live-") as tmp:
        d=Path(tmp);records=d/"records"
        policy,_=live_records(api,repo,main,records)
        need(policy["productionEnabled"] is True,"production stopped by current main policy")
        actor=id_string(os.environ.get("GITHUB_ACTOR_ID"))
        manual=os.environ.get("GITHUB_EVENT_NAME")=="workflow_dispatch"
        pr=approved_pr(api,repo,internal["approvedRegistryCommit"],policy,actor_id=actor,manual=manual)
        path,obj,raw,kind=pr_request(api,repo,pr,d/"pr-request.json",public_api=GitHubClient())
        need(kind=="version" and request_key(obj)==internal["requestId"] and read_blob_at(api,repo,main,path,64*1024)==raw,"request removed/changed after approval")
        need(obj["repositoryId"]==internal["repositoryId"] and obj["repositoryFullName"]==internal["sourceRepository"] and obj["sourceTag"]==internal["sourceTag"] and obj["sourceCommit"]==internal["sourceCommit"],"approved source binding differs")
        r=repo_metadata(scoped,internal["sourceRepository"],internal["repositoryId"])
        actual=tag_commit(scoped,r["full_name"],internal["sourceTag"])
        user=pr["user"];uid=id_string(user["id"])
        is_owner=r["owner"].get("type")=="User" and id_string(r["owner"]["id"])==uid
        if is_owner:
            need(r["owner"]["login"]==user["login"],"personal repository owner login mismatch")
            write=True
        else:
            write=current_permission(scoped,r["full_name"],user)
        drec,trec=static_version(records,obj,uid,r,actual,internal["theme"])
        authorize_version(records,obj,uid,r["id"],{"id":r["owner"]["id"],"login":r["owner"]["login"]},actual,write,actual_repo_full_name=r["full_name"],actual_source_tag=internal["sourceTag"])
        validate_project_for_request(internal["theme"],obj,drec,trec)
        return {"status":"passed","actorId":uid,"repositoryId":internal["repositoryId"],"sourceRepository":internal["sourceRepository"],"sourceCommit":actual,"sourceTag":internal["sourceTag"],"approvedRegistryCommit":internal["approvedRegistryCommit"],"currentMain":main}

def authorize_live(a):
    repo=check_repo_arg(a.repo);runtime(a.root,repo)
    req,raw=load_internal(a.request);api=api_for_workflow()
    client=app_installation_client(a.app_client_id,a.app_private_key,req["sourceRepository"],req["repositoryId"],contents="read")
    try:
        result=live_check(api,client,repo,req)
        result["requestSha256"]=sha256(raw)
        result["checkedAt"]=datetime.datetime.now(datetime.timezone.utc).isoformat()
        save(a.report,result)
        print("Current exact repository authorization passed")
    finally:
        client.revoke()

def receipt_data(path,req,raw):
    b=Path(path).read_bytes();r=load_json(path)
    need(r.get("request")==req and r.get("requestSha256")==sha256(raw) and r.get("keyId")=="official-1","receipt does not bind official approved request bytes")
    need(base64.b64decode(r.get("requestBase64",""),validate=True)==raw,"receipt request bytes differ")
    need(HEX.fullmatch(r.get("androidGateSha256") or "") is not None,"missing actual Android candidate fingerprint")
    return r,sha256(b)

def check_gate_reports(auth,android,req,raw,receipt):
    need(auth.get("status")=="passed" and auth.get("requestSha256")==sha256(raw) and auth.get("repositoryId")==req["repositoryId"] and auth.get("sourceCommit")==req["sourceCommit"] and auth.get("sourceTag")==req["sourceTag"] and auth.get("approvedRegistryCommit")==req["approvedRegistryCommit"] and id_string(auth.get("actorId")),"live authorization report binding failed")
    need(android.get("status")=="passed" and android.get("androidCommit")==ANDROID_COMMIT and android.get("packageSha256")==receipt["androidGateSha256"] and android.get("testsExpected")==3 and android.get("testsPassed")==3 and android.get("verification")=="UNVERIFIED" and type(android.get("methods")) is list and len(android["methods"])==3 and set(android["methods"])==METHODS,"actual Android gate report does not satisfy required methods/package")
    need(type(android.get("device")) is str and re.fullmatch(r"emulator-\d+",android["device"]),"Android gate lacks isolated emulator")

def reserve(a):
    repo=check_repo_arg(a.repo);runtime(a.root,repo);req,raw=load_internal(a.request);receipt,digest=receipt_data(a.receipt,req,raw)
    check_gate_reports(load_json(a.authorization),load_json(a.android_report),req,raw,receipt)
    store=StateStore(api_for_workflow(),repo)
    # No version below/equal to another published version may be introduced.
    for existing in store.list_states():
        other=existing["request"]
        if other["requestId"]!=req["requestId"] and other["theme"]["id"]==req["theme"]["id"]:
            need(other["theme"]["version"]<req["theme"]["version"],"version is not higher than other committed state")
    result=store.reserve(req,receipt,digest,int(a.run_id),int(a.run_attempt))
    save(a.out,result)
    print("Exact release state reserved:",result["mode"])

def freeze(a):
    repo=check_repo_arg(a.repo);runtime(a.root,repo,require_enabled=False);req,raw=load_internal(a.request);receipt,digest=receipt_data(a.receipt,req,raw)
    sb=Path(a.signed_receipt).read_bytes();signed=load_json(a.signed_receipt)
    st=StateStore(api_for_workflow(),repo).freeze(req,receipt,digest,signed,sha256(sb),int(a.artifact_id),int(a.run_id),int(a.run_attempt))
    save(a.out,st)
    print("Exact signed artifact frozen before release")

def frozen_state(store,req,receipt,receipt_digest,signed,signed_raw):
    state,_=store.get(req["requestId"])
    need(state and state.get("status") in {"signed","published"} and state.get("request")==req and state.get("receipt")==receipt and state.get("receiptSha256")==receipt_digest,"no exact frozen signed state")
    need(state.get("signedReceipt")==signed and state.get("signedReceiptSha256")==sha256(signed_raw),"signed artifact differs from immutable freeze")
    return state

def publish(a):
    repo=check_repo_arg(a.repo);runtime(a.root,repo)
    req,raw=load_internal(a.request);receipt,digest=receipt_data(a.receipt,req,raw)
    signed_raw=Path(a.signed_receipt).read_bytes();signed=load_json(a.signed_receipt)
    need(sha256(OFFICIAL_PUBLIC.read_bytes())==OFFICIAL_SHA,"official public trust anchor mismatch")
    b=Path(a.package).read_bytes()
    need(len(b)==signed.get("packageBytes") and sha256(b)==signed.get("packageSha256") and signed.get("keyId")=="official-1","signed artifact hash or key mismatch")
    mem=validate_bytes(b,key_id="official-1",public_key=OFFICIAL_PUBLIC)
    need(sha256(mem["manifest.json"])==receipt["manifestSha256"],"signed manifest differs from approved manifest")
    api=api_for_workflow();store=StateStore(api,repo)
    frozen_state(store,req,receipt,digest,signed,signed_raw)
    client=app_installation_client(a.app_client_id,a.app_private_key,req["sourceRepository"],req["repositoryId"],contents="write")
    try:
        def before():
            frozen_state(store,req,receipt,digest,signed,signed_raw)
            live_check(api,client,repo,req)
        before()
        report=publish_exact(client,req["sourceRepository"],req["repositoryId"],req["sourceTag"],req["sourceCommit"],a.package,signed["packageSha256"],public_key=OFFICIAL_PUBLIC,before_public=before,before_side_effect=before)
        need(report.get("requestId")==req["requestId"] and report.get("publicVerified") is True,"publisher did not prove exact public release")
        save(a.report,report)
        print("Verified public Release and exact signed package")
    finally:
        client.revoke()

def independent_public_check(report):
    pub=GitHubClient()
    repo=checked_repo(report["sourceRepository"]);tag=report["sourceTag"]
    r=repo_metadata(pub,repo,report["repositoryId"])
    need(tag_commit(pub,repo,tag)==report["sourceCommit"],"public tag changed")
    rel=pub.json("GET",f"/repos/{repo}/releases/tags/{quote(tag,safe='')}")
    need(id_string(rel.get("id"))==id_string(report["releaseId"]) and rel.get("draft") is False and rel.get("prerelease") is False and rel.get("tag_name")==tag and rel.get("immutable") is report.get("immutable"),"public release changed")
    assets=pages(pub,f"/repos/{repo}/releases/{id_string(rel['id'])}/assets",100)
    match=[x for x in assets if id_string(x.get("id"))==id_string(report["assetId"])]
    need(len(match)==1 and match[0].get("size")==report["packageBytes"],"public release asset mismatch")
    name=report["requestId"].replace("@","-")+".jdtheme"
    expected=f"https://github.com/{repo}/releases/download/{tag}/{name}"
    need(match[0].get("name")==name and match[0].get("browser_download_url")==expected,"public asset URL differs")
    data=pub.bytes("GET",expected)
    need(len(data)==report["packageBytes"] and sha256(data)==report["packageSha256"],"anonymous package digest mismatch")
    validate_bytes(data,key_id="official-1",public_key=OFFICIAL_PUBLIC)

def catalog_for(policy,cat,states):
    latest={}
    for st in states:
        if st.get("status")!="published":continue
        req=st["request"];r=st["publication"];th=cat.themes.get(req["theme"]["id"])
        if th is None or th["status"]!="active" or th["repositoryId"]!=req["repositoryId"] or th["repositoryFullName"]!=req["sourceRepository"]:continue
        if not any(cat.developers.get(x,{}).get("status")=="active" for x in th["authorizedDeveloperIds"]):continue
        if r.get("publicVerified") is not True or r.get("keyId")!="official-1":continue
        if policy["requireImmutableReleases"] and r.get("immutable") is not True:continue
        tid=th["themeId"];v=req["theme"]["version"]
        if tid not in latest or latest[tid]["version"]<v:
            latest[tid]={"id":tid,"kind":th["kind"],"name":req["theme"]["name"],"author":req["theme"]["author"],"description":th["description"],"repository":th["repositoryFullName"],"repositoryUrl":"https://github.com/"+th["repositoryFullName"],"version":v,"displayVersion":req["theme"]["displayVersion"],"releaseId":r["releaseId"],"packageSha256":r["packageSha256"]}
    return {"catalogVersion":1,"themes":[latest[x] for x in sorted(latest)]}

def record_published(a):
    repo=check_repo_arg(a.repo);runtime(a.root,repo,require_enabled=False);api=api_for_workflow()
    report=load_json(a.report)
    need(report.get("publicVerified") is True and report.get("keyId")=="official-1" and report.get("signer")=="official" and report.get("testPrivate") is False,"non-official/non-public report")
    independent_public_check(report)
    store=StateStore(api,repo);st=store.mark_published(report)
    with tempfile.TemporaryDirectory(prefix="registry-catalog-") as tmp:
        policy,cat=live_records(api,repo,current_main(api,repo),Path(tmp))
        # Record real published outcome even if authorization was later revoked,
        # but omit suspended/revoked/non-immutable versions from the public catalog.
        store.write_catalog(catalog_for(policy,cat,store.list_states()))
    save(a.out,st)
    print("Public release independently verified and recorded; catalog regenerated")

def refresh_catalog(a):
    repo=check_repo_arg(a.repo);policy,_=runtime(a.root,repo,require_enabled=False);need(id_string(os.environ.get("GITHUB_ACTOR_ID")) in policy["maintainerIds"],"catalog refresh must be initiated by a trusted maintainer");api=api_for_workflow()
    with tempfile.TemporaryDirectory(prefix="registry-catalog-") as tmp:
        policy,cat=live_records(api,repo,current_main(api,repo),Path(tmp))
        s=StateStore(api,repo);obj=catalog_for(policy,cat,s.list_states())
        s.write_catalog(obj)
    save(a.out,obj)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);subs=parser.add_subparsers(dest="command",required=True)
    def add(name, func, fields):
        p=subs.add_parser(name)
        for f in ("root","repo",*fields):p.add_argument("--"+f,required=True)
        p.set_defaults(run=func)
        return p
    p=add("validate-pr",pr_preflight,("pr","report"));p._option_string_actions["--pr"].type=int
    p=add("resolve-approved",resolve_approved,("sha","event","actor","out","source-dir"));p.add_argument("--request",default="")
    add("authorize-live",authorize_live,("request","app-client-id","app-private-key","report"))
    add("state-reserve",reserve,("request","receipt","run-id","run-attempt","authorization","android-report","out"))
    add("state-freeze",freeze,("request","receipt","signed-receipt","artifact-id","run-id","run-attempt","out"))
    add("publish",publish,("request","receipt","package","signed-receipt","app-client-id","app-private-key","report"))
    add("state-published",record_published,("report","out"))
    add("refresh-catalog",refresh_catalog,("out",))
    args=parser.parse_args(argv)
    try:
        args.run(args)
        return 0
    except Exception as exc:
        # Error messages are deliberately bounded and never dump HTTP response body,
        # untrusted JSON, exception traceback, environment values or credentials.
        msg=str(exc).replace("\r"," ").replace("\n"," ")[:240]
        print(f"Registry gate rejected: {type(exc).__name__}: {msg}",file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
