"""Fail-closed release-state store. No network is used except via injected client.

State schema v1: immutable request, canonical approval/receipt digest and exact
prepared/gate/manifest hashes, signing run/attempt; signed freezes artifact ID
and signed receipt; published adds independently verified publication report.
A stranded signing lock is deliberately NOT resumable or automatically reset.
Only the release-state branch is writable; administrators provision it separately.
"""
import base64
import re
from urllib.parse import quote
from package_pipeline import canonical, parse_request, RECEIPT_FIELDS, SHA, COMMIT
from theme_pack import digest, readjson, need, ID, MAX_JSON, MAX_ZIP

REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
SIGNED_FIELDS = {"receiptVersion", "requestId", "sourceRepository", "sourceCommit", "repositoryId", "sourceTag", "approvedRegistryCommit", "toolCommit", "approvalSha256", "manifestSha256", "keyId", "packageSha256", "packageBytes"}
REPORT_FIELDS = {"requestId", "repositoryId", "sourceRepository", "sourceTag", "sourceCommit", "keyId", "packageSha256", "packageBytes", "releaseId", "assetId", "publicVerified", "draft", "prerelease", "immutable", "signer", "testPrivate"}
BASE_FIELDS = {"stateVersion", "status", "request", "receipt", "receiptSha256", "runId", "attempt"}
FROZEN_FIELDS = {"signedReceipt", "signedReceiptSha256", "signedArtifactId"}
MAX_STATES = 10000

def positive(value, label):
    need(type(value) is int and 1 <= value <= 2**63-1, "invalid "+label)
    return value

def sha(value, label):
    need(type(value) is str and SHA.fullmatch(value), "invalid "+label)
    return value

def missing(exc):
    return any(getattr(exc, name, None)==404 for name in ("status", "status_code", "code"))

def conflict(exc):
    return any(getattr(exc, name, None) in (409,422) for name in ("status", "status_code", "code"))

def state_path(request_id):
    need(type(request_id) is str and request_id.count("@")==1, "invalid request ID")
    theme,version=request_id.split("@")
    need(len(theme)<=80 and ID.fullmatch(theme) and not theme.startswith("builtin."), "invalid theme ID")
    need(re.fullmatch(r"[1-9][0-9]{0,9}",version) and int(version)<=2147483647, "invalid theme version")
    return "state/"+theme+"/"+version+".json"

def bind(request, receipt, receipt_sha):
    need(parse_request(canonical(request))==request,"invalid request")
    state_path(request["requestId"])
    need(type(receipt) is dict and set(receipt)==RECEIPT_FIELDS and type(receipt["receiptVersion"]) is int and receipt["receiptVersion"]==1,"invalid receipt")
    need(receipt["request"]==request and receipt["keyId"]=="official-1","request/official key mismatch")
    need(type(receipt["requestBase64"]) is str and len(receipt["requestBase64"])<=MAX_JSON*2,"invalid request base64")
    raw=base64.b64decode(receipt["requestBase64"],validate=True)
    need(parse_request(raw)==request and digest(raw)==sha(receipt["requestSha256"],"request hash"),"request binding mismatch")
    need(type(receipt["toolSha256"]) is dict and set(receipt["toolSha256"])=={"theme_pack.py","package_pipeline.py"},"invalid tool hashes")
    for v in receipt["toolSha256"].values(): sha(v,"tool hash")
    for key in ("preparedSha256","manifestSha256","androidGateSha256"): sha(receipt[key],key)
    need(digest(canonical(receipt))==sha(receipt_sha,"receipt hash"),"receipt digest mismatch")

def validate_signed(request, receipt, receipt_sha, signed, signed_sha):
    need(type(signed) is dict and set(signed)==SIGNED_FIELDS and type(signed["receiptVersion"]) is int and signed["receiptVersion"]==1,"invalid signed receipt")
    for field in ("requestId","sourceRepository","sourceCommit","repositoryId","sourceTag","approvedRegistryCommit","toolCommit"):
        need(signed[field]==request[field],"signed receipt mismatch: "+field)
    need(signed["approvalSha256"]==receipt_sha and signed["manifestSha256"]==receipt["manifestSha256"] and signed["keyId"]=="official-1","signed approval mismatch")
    sha(signed["packageSha256"],"package hash")
    need(positive(signed["packageBytes"],"package bytes")<=MAX_ZIP,"package bytes limit")
    need(digest(canonical(signed))==sha(signed_sha,"signed receipt hash"),"signed receipt digest mismatch")

def validate_report(state, report):
    need(type(report) is dict and REPORT_FIELDS<=set(report),"publication report missing fields")
    r=state["request"]; s=state["signedReceipt"]
    for key in ("requestId","repositoryId","sourceRepository","sourceTag","sourceCommit"): need(report[key]==r[key],"publication identity mismatch: "+key)
    for key in ("packageSha256","packageBytes","keyId"): need(type(report[key]) is type(s[key]) and report[key]==s[key],"publication package mismatch: "+key)
    need(report["signer"]=="official" and report["testPrivate"] is False,"test publication forbidden")
    need(report["publicVerified"] is True and report["draft"] is False and report["prerelease"] is False and type(report["immutable"]) is bool,"release is not verified public")
    positive(report["releaseId"],"release id");positive(report["assetId"],"asset id")

def validate_state(state, request_id):
    need(type(state) is dict and type(state.get("stateVersion")) is int and state["stateVersion"]==1,"invalid state schema")
    status=state.get("status")
    need(status in ("signing","signed","published"),"invalid state status")
    keys=BASE_FIELDS|(FROZEN_FIELDS if status!="signing" else set())|({"publication"} if status=="published" else set())
    need(set(state)==keys,"invalid state fields")
    request=state["request"]
    need(request["requestId"]==request_id,"state path identity mismatch")
    bind(request,state["receipt"],state["receiptSha256"])
    positive(state["runId"],"run id");positive(state["attempt"],"attempt")
    if status!="signing":
        validate_signed(request,state["receipt"],state["receiptSha256"],state["signedReceipt"],state["signedReceiptSha256"])
        positive(state["signedArtifactId"],"artifact id")
    if status=="published": validate_report(state,state["publication"])
    return state

class StateStore:
    def __init__(self,client,registry_repo,branch="release-state"):
        need(type(registry_repo) is str and REPO.fullmatch(registry_repo),"invalid registry repository")
        need(branch=="release-state","only release-state branch allowed")
        self.client=client; self.registry_repo=registry_repo; self.branch=branch
        self.base="/repos/"+registry_repo

    def _ensure_branch(self):
        try: ref=self.client.json("GET",self.base+"/git/ref/heads/release-state")
        except Exception as exc:
            if missing(exc): raise ValueError("release-state branch missing; administrator must provision it") from exc
            raise
        need(type(ref) is dict and ref.get("ref")=="refs/heads/release-state","unexpected state branch")
        need(type(ref.get("object")) is dict and COMMIT.fullmatch(ref["object"].get("sha","")),"invalid state branch SHA")

    def _get(self,path):
        self._ensure_branch()
        url=self.base+"/contents/"+quote(path,safe="/")+"?ref=release-state"
        try: response=self.client.json("GET",url)
        except Exception as exc:
            if missing(exc): return None,None
            raise
        need(type(response) is dict and response.get("type")=="file" and response.get("path")==path and response.get("encoding")=="base64","invalid Contents API result")
        blob=response.get("sha"); need(type(blob) is str and COMMIT.fullmatch(blob),"invalid blob SHA")
        content=response.get("content")
        need(type(content) is str and len(content)<=MAX_JSON*2,"invalid state content")
        raw=base64.b64decode(content.replace("\n",""),validate=True)
        need(len(raw)<=MAX_JSON,"state content limit")
        # Git content identity independently checked, guarding against malformed responses.
        import hashlib
        expected=hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()
        need(blob==expected,"blob content mismatch")
        value=readjson(raw);need(type(value) is dict,"state content must be an object")
        return value,blob

    def _put(self,path,value,blob=None):
        self._ensure_branch()
        raw=canonical(value); need(len(raw)<=MAX_JSON,"state content limit")
        body={"message":"Update release state: "+path,"branch":"release-state","content":base64.b64encode(raw).decode("ascii")}
        if blob is not None:
            need(type(blob) is str and COMMIT.fullmatch(blob),"invalid CAS blob SHA")
            body["sha"]=blob
        try: result=self.client.json("PUT",self.base+"/contents/"+quote(path,safe="/"),body)
        except Exception as exc:
            if conflict(exc): raise ValueError("release-state CAS conflict; no retry or signing allowed") from exc
            raise
        import hashlib
        expected=hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()
        need(type(result) is dict and type(result.get("content")) is dict and result["content"].get("sha")==expected,"uncertain CAS result; administrator recovery required")
        return result

    def get(self,requestId):
        state,blob=self._get(state_path(requestId))
        return (validate_state(state,requestId),blob) if state is not None else (None,None)

    def reserve(self,request,receipt,receiptSha,runId,attempt):
        bind(request,receipt,receiptSha)
        positive(runId,"run id");positive(attempt,"attempt")
        rid=request["requestId"]; state,blob=self.get(rid)
        if state is None:
            state={"stateVersion":1,"status":"signing","request":request,"receipt":receipt,"receiptSha256":receiptSha,"runId":runId,"attempt":attempt}
            validate_state(state,rid)
            self._put(state_path(rid),state)
            return {"mode":"new","signedArtifactId":None,"state":state}
        need(state["request"]==request and state["receipt"]==receipt and state["receiptSha256"]==receiptSha,"existing release lock binding differs")
        need(state["status"]!="signing","signing lock already exists; uncertain signature state, administrator recovery required; do not re-sign")
        return {"mode":"resume" if state["status"]=="signed" else "published","signedArtifactId":state["signedArtifactId"],"state":state}

    def freeze(self,request,receipt,receiptSha,signedReceipt,signedReceiptSha,artifactId,runId,attempt):
        bind(request,receipt,receiptSha);validate_signed(request,receipt,receiptSha,signedReceipt,signedReceiptSha)
        positive(artifactId,"artifact id");positive(runId,"run id");positive(attempt,"attempt")
        rid=request["requestId"];state,blob=self.get(rid)
        need(state is not None,"signing lock absent")
        need(state["request"]==request and state["receipt"]==receipt and state["receiptSha256"]==receiptSha and state["runId"]==runId and state["attempt"]==attempt,"signing lock owner/binding mismatch")
        if state["status"]!="signing":
            need(state["signedReceipt"]==signedReceipt and state["signedReceiptSha256"]==signedReceiptSha and state["signedArtifactId"]==artifactId,"frozen artifact conflict")
            return state
        state={**state,"status":"signed","signedArtifactId":artifactId,"signedReceipt":signedReceipt,"signedReceiptSha256":signedReceiptSha}
        validate_state(state,rid);self._put(state_path(rid),state,blob);return state

    def mark_published(self,report):
        rid=report["requestId"];state,blob=self.get(rid)
        need(state is not None and state["status"]!="signing","signed state absent")
        validate_report(state,report)
        if state["status"]=="published":
            need(state["publication"]==report,"published report differs")
            return state
        state={**state,"status":"published","publication":report}
        validate_state(state,rid);self._put(state_path(rid),state,blob);return state

    def list_states(self):
        self._ensure_branch()
        response=self.client.json("GET",self.base+"/git/trees/release-state?recursive=1")
        need(type(response) is dict and response.get("truncated") is False and type(response.get("tree")) is list,"incomplete state tree")
        paths=set()
        for entry in response["tree"]:
            path=entry.get("path","")
            if not path.startswith("state/"): continue
            if entry.get("type")=="tree": continue
            parts=path.split("/")
            need(entry.get("type")=="blob" and entry.get("mode")=="100644" and len(parts)==3 and parts[2].endswith(".json"),"invalid state tree path")
            rid=parts[1]+"@"+parts[2][:-5]
            need(state_path(rid)==path and rid not in paths,"duplicate/invalid state path")
            paths.add(rid)
            need(len(paths)<=MAX_STATES,"too many state records")
        states=[]
        for rid in sorted(paths):
            state,_=self.get(rid);need(state is not None,"state tree changed during listing");states.append(state)
        return states

    def write_catalog(self,catalog):
        # CLI assembles and independently verifies publication/active/immutability.
        # This storage layer only writes the exact supplied canonical object by CAS.
        need(type(catalog) is dict,"catalog must be an object")
        _,blob=self._get("catalog.json")
        return self._put("catalog.json",catalog,blob)
