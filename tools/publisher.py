"""Publish one previously approved package, without moving tags or overwriting assets."""
import re, tempfile
from pathlib import Path
from urllib.parse import quote, urlencode
from github_client import GitHubClient, APIError, repo_path
from theme_pack import MAX_ZIP, digest, need, verify_archive

SHA=re.compile(r"[0-9a-f]{64}")
COMMIT=re.compile(r"[0-9a-f]{40}")
TAG=re.compile(r"v[0-9]+(?:\.[0-9]+){2}(?:[-+][A-Za-z0-9.-]+)?")

def resolve_tag(client,repo,tag):
    need(isinstance(tag,str) and TAG.fullmatch(tag),"invalid release tag")
    path=repo_path(repo)
    ref=client.json("GET",path+"/git/ref/tags/"+quote(tag,safe=""))
    need(isinstance(ref,dict) and ref.get("ref")=="refs/tags/"+tag,"tag identity mismatch")
    obj=ref.get("object");seen=set()
    for _ in range(9):
        need(isinstance(obj,dict) and isinstance(obj.get("sha"),str) and COMMIT.fullmatch(obj["sha"]),"invalid tag target")
        kind,sha=obj.get("type"),obj["sha"]
        need(sha not in seen,"tag cycle")
        seen.add(sha)
        if kind=="commit":return sha
        need(kind=="tag","tag does not point to a commit")
        annotated=client.json("GET",path+"/git/tags/"+sha)
        need(isinstance(annotated,dict) and annotated.get("sha")==sha,"annotated tag identity mismatch")
        obj=annotated.get("object")
    raise ValueError("too many annotated tag levels")

def _pages(client,path):
    for page in range(1,101):
        sep="&" if "?" in path else "?"
        chunk=client.json("GET",path+sep+f"per_page=100&page={page}")
        need(isinstance(chunk,list) and len(chunk)<=100,"invalid paginated GitHub response")
        yield from chunk
        if len(chunk)<100:return
    raise ValueError("GitHub list exceeds safe pagination bound")

def _id(obj):
    value=obj.get("id") if isinstance(obj,dict) else None
    need(type(value) is int and value>0,"invalid GitHub resource ID")
    return value

def _repository(client,repo,repo_id,private):
    info=client.json("GET",repo_path(repo))
    need(isinstance(info,dict) and str(_id(info))==str(repo_id) and info.get("full_name","").casefold()==repo.casefold(),"repository identity mismatch")
    need(type(info.get("private")) is bool and info["private"]==private,"repository visibility does not match publication mode")
    return info

def _lookup_release(client,path,tag):
    found=[r for r in _pages(client,path+"/releases") if isinstance(r,dict) and r.get("tag_name")==tag]
    need(len(found)<=1,"multiple releases for the same tag")
    return found[0] if found else None

def _release(client,path,rid,tag):
    r=client.json("GET",path+f"/releases/{rid}")
    need(isinstance(r,dict) and _id(r)==rid and r.get("tag_name")==tag and type(r.get("draft")) is bool and r.get("prerelease") is False,"release identity or flags mismatch")
    return r

def _assets(client,path,rid):
    assets=list(_pages(client,path+f"/releases/{rid}/assets"))
    by_name={}
    for a in assets:
        _id(a)
        name=a.get("name")
        need(isinstance(name,str) and name not in by_name,"duplicate/invalid release asset names")
        by_name[name]=a
    return by_name

def _verify_asset(client,path,asset,expected):
    aid=_id(asset)
    need(asset.get("state")=="uploaded" and type(asset.get("size")) is int and asset["size"]==len(expected),"existing asset incomplete or wrong size")
    received=client.bytes("GET",path+f"/releases/assets/{aid}",headers={"Accept":"application/octet-stream"})
    need(received==expected,"existing asset bytes differ; refusing overwrite")
    return aid

def _snapshot_package(package_path,package_sha,public_key,key_id):
    with Path(package_path).open("rb") as f:raw=f.read(MAX_ZIP+1)
    need(0<len(raw)<=MAX_ZIP and digest(raw)==package_sha,"local package SHA mismatch")
    with tempfile.TemporaryDirectory(prefix="jdtheme-publish-") as d:
        file=Path(d)/"package.jdtheme";file.write_bytes(raw)
        manifest=verify_archive(file,public_key,key_id)
    return raw,manifest

def publish_exact(client,repo,repo_id,tag,commit,package_path,package_sha,*,public_key,key_id="official-1",test_private=False,public_client=None,before_public=None,before_side_effect=None):
    need(test_private or callable(before_public),"official publication requires trusted authorization callback")
    need(before_side_effect is None or callable(before_side_effect),"invalid side-effect callback")
    def authorize_write():
        if before_side_effect:before_side_effect()
    need(type(test_private) is bool and ((key_id=="test-1" and test_private) or (key_id=="official-1" and not test_private)),"test signing must use explicit private test mode")
    need(type(repo_id) in (int,str) and re.fullmatch(r"[1-9][0-9]{0,19}",str(repo_id)),"invalid repository id")
    need(isinstance(commit,str) and COMMIT.fullmatch(commit) and isinstance(package_sha,str) and SHA.fullmatch(package_sha),"invalid approved digest/commit")
    # Verify exact local bytes and signature before the first remote operation.
    package,manifest=_snapshot_package(package_path,package_sha,public_key,key_id)
    need(tag=="v"+manifest["displayVersion"],"approved tag and manifest version differ")
    name=f'{manifest["id"]}-{manifest["version"]}.jdtheme'
    checksum_name=name+".sha256"
    checksum=f"{package_sha}  {name}\n".encode("ascii")
    desired={name:package,checksum_name:checksum}
    path=repo_path(repo)
    _repository(client,repo,repo_id,test_private)
    def ensure_tag():
        need(resolve_tag(client,repo,tag)==commit,"approved source tag moved")
    ensure_tag()
    r=_lookup_release(client,path,tag)
    if r is None:
        ensure_tag()
        authorize_write()
        ensure_tag()
        r=client.json("POST",path+"/releases",{"tag_name":tag,"target_commitish":commit,"name":tag,"body":"JustDid theme package; SHA-256 sidecar included.","draft":True,"prerelease":False})
    rid=_id(r)
    r=_release(client,path,rid,tag)
    assets=_assets(client,path,rid)
    # Check all existing desired names before any upload; unrelated assets are never touched.
    for asset_name,expected in desired.items():
        if asset_name in assets:_verify_asset(client,path,assets[asset_name],expected)
        else:need(r["draft"],"published release lacks approved asset; cannot mutate")
    for asset_name,expected in desired.items():
        if asset_name in assets:continue
        ensure_tag()
        # Build the uploads endpoint from fixed repository/id, never trust upload_url or templates.
        upload="https://uploads.github.com"+path+f"/releases/{rid}/assets?"+urlencode({"name":asset_name})
        authorize_write()
        ensure_tag()
        uploaded=client.json("POST",upload,expected,headers={"Content-Type":"application/octet-stream"})
        need(isinstance(uploaded,dict) and uploaded.get("name")==asset_name,"unexpected uploaded asset identity")
        _verify_asset(client,path,uploaded,expected)
    assets=_assets(client,path,rid)
    ids={n:_verify_asset(client,path,assets[n],b) for n,b in desired.items()}
    # Signature has been checked on byte-identical local package; all remote bytes must match.
    ensure_tag()
    r=_release(client,path,rid,tag)
    if r["draft"]:
        authorize_write()
        if before_public:before_public()
        ensure_tag()
        client.json("PATCH",path+f"/releases/{rid}",{"draft":False})
    r=_release(client,path,rid,tag)
    need(not r["draft"],"release is still draft")
    ensure_tag()
    # Reverify exact assets after publication, catching upload replacement.
    assets=_assets(client,path,rid)
    need(all(_verify_asset(client,path,assets[n],b)==ids[n] for n,b in desired.items()),"published asset identity changed")
    # A resumed already-public release must also satisfy current authorization before report.
    if before_public:before_public()
    public_verified=False
    if not test_private:
        public=public_client or GitHubClient()
        need(not isinstance(public,GitHubClient) or public._token is None,"public verification must be anonymous")
        # Unauthenticated API metadata plus direct anonymous *browser* download.
        pub=_release(public,path,rid,tag)
        need(not pub["draft"],"release is not publicly visible")
        pub_assets=_assets(public,path,rid)
        for n,b in desired.items():
            need(_id(pub_assets[n])==ids[n] and pub_assets[n].get("size")==len(b),"public asset identity mismatch")
            url="https://github.com/"+repo+"/releases/download/"+quote(tag,safe="")+"/"+quote(n,safe="")
            need(public.bytes("GET",url)==b,"anonymous public download differs")
        need(resolve_tag(public,repo,tag)==commit,"public tag changed")
        need(pub.get("immutable") is True or pub.get("immutable") is False or pub.get("immutable") is None,"invalid immutable state")
        need((pub.get("immutable") is True)==(r.get("immutable") is True),"public/private immutable state differs")
        public_verified=True
    return {"requestId":f'{manifest["id"]}@{manifest["version"]}',"sourceRepository":repo,"sourceTag":tag,"sourceCommit":commit,"packageSha256":package_sha,"packageBytes":len(package),"repo":repo,"repositoryId":str(repo_id),"tag":tag,"commit":commit,"releaseId":rid,
            "assetId":ids[name],"assetName":name,"checksumAssetId":ids[checksum_name],
            "sha256":package_sha,"size":len(package),"immutable":r.get("immutable") is True,
            "draft":False,"prerelease":False,"publicVerified":public_verified,"keyId":key_id,
            "signer":"official" if key_id=="official-1" else "test","testPrivate":test_private}
