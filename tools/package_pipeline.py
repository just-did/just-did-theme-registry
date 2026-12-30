#!/usr/bin/env python3
"""Two-stage package preparation and signing. The approval input must be supplied by trusted control plane, not by the artifact."""
import argparse, base64, io, json, re, stat, sys, tempfile, zipfile
from pathlib import Path
from theme_pack import (MAX_JSON, MAX_ZIP, MAX_TOTAL, MAX_FILES, ID, KNOWN_CAPS,
                        VISUAL_CAP, UNSIGNED_KEY_ID, need, readjson, digest, files_under,
                        verify_archive, validate_visual_manifest, private, loadpub, freshwrite)
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

OFFICIAL_SHA256 = "0ee1ba091628fe571870d228dc3da076855167bb2598e6ad3c967ca0ac43ae3c"
SHA = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
REQ_FIELDS = {"requestVersion","requestId","repositoryId","sourceRepository","sourceTag","sourceCommit","approvedRegistryCommit","toolCommit","theme"}
THEME_FIELDS = {"metadataVersion","id","name","author","description","version","displayVersion","minAppVersionCode","requiredCapabilities"}
RECEIPT_FIELDS = {"receiptVersion","request","requestSha256","requestBase64","keyId","toolSha256","preparedSha256","manifestSha256","androidGateSha256"}

def canonical(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False)+"\n").encode("utf-8")

def bounded(path, maximum):
    with Path(path).open("rb") as f: raw=f.read(maximum+1)
    need(len(raw)<=maximum,"input exceeds limit")
    return raw

def safe_metadata(v, limit):
    return type(v) is str and 0<len(v)<=limit and bool(v.strip()) and not re.search(r"[\x00-\x1f\x7f-\x9f]",v)

def parse_request(raw):
    r=readjson(raw)
    need(type(r) is dict and set(r)==REQ_FIELDS,"request fields mismatch")
    need(type(r["requestVersion"]) is int and r["requestVersion"]==1,"unsupported request version")
    t=r["theme"]
    need(type(t) is dict and set(t)==THEME_FIELDS and type(t["metadataVersion"]) is int and t["metadataVersion"]==1,"theme metadata fields mismatch")
    need(type(t["id"]) is str and len(t["id"])<=80 and ID.fullmatch(t["id"]) and not t["id"].startswith("builtin."),"invalid theme id")
    for field in ("version","minAppVersionCode"):
        need(type(t[field]) is int and 1<=t[field]<=2147483647,"invalid theme integer")
    for field,limit in (("name",100),("author",100),("description",2000),("displayVersion",64)):
        need(safe_metadata(t[field],limit),"invalid metadata")
    need(re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}(?:[-+][A-Za-z0-9.-]+)?",t["displayVersion"]),"invalid displayVersion")
    need(r["requestId"]==f'{t["id"]}@{t["version"]}',"request identity mismatch")
    need(type(r["repositoryId"]) is str and re.fullmatch(r"[1-9][0-9]{0,19}",r["repositoryId"]),"invalid repository id")
    need(type(r["sourceRepository"]) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}",r["sourceRepository"]),"invalid repository")
    need(r["sourceTag"]=="v"+t["displayVersion"],"source tag mismatch")
    for field in ("sourceCommit","approvedRegistryCommit","toolCommit"):
        need(type(r[field]) is str and COMMIT.fullmatch(r[field]),"invalid commit identity")
    caps=t["requiredCapabilities"]
    need(type(caps) is list and all(type(c) is str for c in caps) and len(set(caps))==len(caps) and set(caps)<=KNOWN_CAPS and "diary.dynamic.v1" in caps,"invalid capabilities")
    return r

def tool_hashes():
    directory=Path(__file__).resolve().parent
    return {name:digest((directory/name).read_bytes()) for name in ("theme_pack.py","package_pipeline.py")}

def build_manifest(request, data, key_id):
    t=request["theme"]; caps=t["requiredCapabilities"]
    need(key_id in ("official-1","test-1",UNSIGNED_KEY_ID),"unsupported signing mode")
    m=dict(schemaVersion=1,homeContractVersion=1,globalFormat="DTCG-2025.10",id=t["id"],
        name=t["name"],author=t["author"],version=t["version"],displayVersion=t["displayVersion"],
        minAppVersionCode=t["minAppVersionCode"],minRendererVersion=2 if VISUAL_CAP in caps else 1,
        requiredCapabilities=caps,global_="global.json",home="home.json",keyId=key_id,
        files=[dict(path=n,bytes=len(b),sha256=digest(b)) for n,b in sorted(data.items())])
    m["global"]=m.pop("global_")
    templates={k:n for k,n in (("dayHeader","diary/day-header.json"),("entry","diary/entry.json")) if n in data}
    if templates:m["diaryTemplates"]=templates
    validate_visual_manifest(m,data)
    return canonical(m)

def archive_bytes(members):
    need(len(members)<=MAX_FILES and sum(map(len,members.values()))<=MAX_TOTAL,"archive limits exceeded")
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED,allowZip64=False) as z:
        for n,b in sorted(members.items()):
            info=zipfile.ZipInfo(n,(2020,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
            info.create_system=3;info.external_attr=(stat.S_IFREG|0o644)<<16
            z.writestr(info,b)
    raw=out.getvalue();need(len(raw)<=MAX_ZIP,"archive exceeds compressed limit")
    return raw

def validate_bytes(blob, *, key_id, prepared=False, unsigned=False, public_key=None):
    # Verify and read one private snapshot, not the caller-controlled path twice.
    with tempfile.TemporaryDirectory(prefix="jdtheme-verify-") as tmp:
        path=Path(tmp)/"snapshot.jdtheme";path.write_bytes(blob)
        verify_archive(path, public_key, key_id, prepared=prepared,unsigned=unsigned)
        with zipfile.ZipFile(path) as z:
            members={info.filename:z.read(info) for info in z.infolist()}
    return members

def publish_new(files):
    outputs=[Path(p).resolve() for p,_ in files]
    need(len(set(outputs))==len(outputs) and not any(p.exists() for p in outputs),"output exists or is duplicated")
    created=[]
    try:
        for path,blob in zip(outputs,(b for _,b in files)):
            freshwrite(path,blob);created.append(path)
    except BaseException:
        for path in created:path.unlink(missing_ok=True)
        raise

def prepare(a):
    request_raw=bounded(a.request,MAX_JSON);request=parse_request(request_raw)
    data=files_under(a.src)
    raw=build_manifest(request,data,a.key_id)
    prepared=archive_bytes({**data,"manifest.json":raw})
    validate_bytes(prepared,key_id=a.key_id,prepared=True)
    gate=None
    if a.android_gate_out:
        gate_raw=build_manifest(request,data,UNSIGNED_KEY_ID)
        gate=archive_bytes({**data,"manifest.json":gate_raw})
        validate_bytes(gate,key_id=UNSIGNED_KEY_ID,unsigned=True)
    receipt=dict(receiptVersion=1,request=request,requestSha256=digest(request_raw),
        requestBase64=base64.b64encode(request_raw).decode("ascii"),keyId=a.key_id,toolSha256=tool_hashes(),
        preparedSha256=digest(prepared),manifestSha256=digest(raw),androidGateSha256=digest(gate) if gate is not None else None)
    files=[(a.out,prepared),(a.metadata,canonical(receipt))]
    if gate is not None:files.append((a.android_gate_out,gate))
    src=Path(a.src).resolve()
    need(all(src not in Path(p).resolve().parents for p,_ in files),"outputs must be outside source")
    publish_new(files)
    print("Prepared",request["requestId"],receipt["preparedSha256"])

def sign(a):
    # The independently transported protected approval is essential. Artifact metadata alone is never accepted.
    need(Path(a.receipt).resolve()!=Path(a.approval).resolve(),"protected approval must be independently supplied")
    receipt_raw=bounded(a.receipt,MAX_JSON);approval_raw=bounded(a.approval,MAX_JSON)
    need(receipt_raw==approval_raw,"artifact receipt differs from protected approval")
    receipt=readjson(receipt_raw)
    need(type(receipt) is dict and set(receipt)==RECEIPT_FIELDS and receipt["receiptVersion"]==1,"invalid receipt")
    need(receipt_raw==canonical(receipt),"receipt is not canonical")
    req_raw=base64.b64decode(receipt["requestBase64"],validate=True)
    request=parse_request(req_raw)
    need(request==receipt["request"] and digest(req_raw)==receipt["requestSha256"],"request binding mismatch")
    need(receipt["toolSha256"]==tool_hashes(),"tool bytes differ from approved preparation")
    need(a.key_id==receipt["keyId"],"signing mode mismatch")
    for k in ("preparedSha256","manifestSha256"):
        need(type(receipt[k]) is str and SHA.fullmatch(receipt[k]),"invalid receipt digest")
    gate=receipt["androidGateSha256"];need(gate is None or isinstance(gate,str) and SHA.fullmatch(gate),"invalid gate digest")
    prepared=bounded(a.prepared,MAX_ZIP)
    need(digest(prepared)==receipt["preparedSha256"],"prepared artifact hash mismatch")
    data=validate_bytes(prepared,key_id=a.key_id,prepared=True)
    raw=data.pop("manifest.json")
    need(digest(raw)==receipt["manifestSha256"] and raw==build_manifest(request,data,a.key_id),"manifest differs from approved request and payload")
    # Canonical container comparison protects central/local layout, hidden extras and suffixes.
    need(prepared==archive_bytes({**data,"manifest.json":raw}),"prepared ZIP is not canonical")
    public_raw=bounded(a.public_key,4096)
    need((digest(public_raw)==OFFICIAL_SHA256)==(a.key_id=="official-1"),"public key does not match selected trust mode")
    pub=loadpub(a.public_key)
    need(pub.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)==public_raw,"public DER is not canonical")
    need(not Path(a.out).exists() and (not a.metadata or not Path(a.metadata).exists()),"output exists; no overwrite")
    # Private key is read only after approval, source, package and pinned trust checks.
    key=private(a.private_key)
    need(key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)==public_raw,"private/public mismatch")
    signature=key.sign(raw,ec.ECDSA(hashes.SHA256()))
    final=archive_bytes({**data,"manifest.json":raw,"manifest.sig":signature})
    validate_bytes(final,key_id=a.key_id,public_key=a.public_key)
    signed=dict(receiptVersion=1,requestId=request["requestId"],sourceRepository=request["sourceRepository"],
        sourceCommit=request["sourceCommit"],repositoryId=request["repositoryId"],sourceTag=request["sourceTag"],
        approvedRegistryCommit=request["approvedRegistryCommit"],toolCommit=request["toolCommit"],
        approvalSha256=digest(approval_raw),manifestSha256=digest(raw),keyId=a.key_id,
        packageSha256=digest(final),packageBytes=len(final))
    outputs=[(a.out,final)]
    if a.metadata:outputs.append((a.metadata,canonical(signed)))
    publish_new(outputs)
    print("Signed",request["requestId"],signed["packageSha256"])

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="cmd",required=True)
    prep=sub.add_parser("prepare-official")
    for n in ("src","request","out","metadata"):prep.add_argument("--"+n,required=True)
    prep.add_argument("--android-gate-out");prep.set_defaults(run=prepare)
    signing=sub.add_parser("sign-approved")
    for n in ("prepared","receipt","approval","private-key","public-key","out"):signing.add_argument("--"+n,required=True)
    signing.add_argument("--metadata");signing.set_defaults(run=sign)
    for c in (prep,signing):c.add_argument("--key-id",choices=("official-1","test-1"),default="official-1")
    a=p.parse_args()
    try:a.run(a)
    except Exception as e:
        print("ERROR:",str(e) or type(e).__name__,file=sys.stderr);return 2
    return 0

if __name__=="__main__":sys.exit(main())
