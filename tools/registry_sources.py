"""Read-only trusted source and approval gates. No repository code is executed."""
from __future__ import annotations
import base64
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote
from registry_core import load_registry, load_json, validate, authorize_version, validate_project_for_request, id_string
from theme_pack import pathcheck, files_under, validate_native_assets

REGISTRY = "just-did/just-did-theme-registry"
STATE_BRANCH = "release-state"
ANDROID_COMMIT = "cbbb65646180ea2aefb51c7bf48889594223fac9"
SHA = re.compile(r"^[0-9a-f]{40}$")
HEX = re.compile(r"^[0-9a-f]{64}$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
ID = re.compile(r"^[a-z][a-z0-9]*(?:[.-][a-z0-9]+)+$")
VERSION_PATH = re.compile(r"^requests/([a-z][a-z0-9]*(?:[.-][a-z0-9]+)+)/([1-9][0-9]{0,9})\.json$")
REGISTRATION_PATH = re.compile(r"^requests/registrations/([1-9][0-9]*)/([a-z][a-z0-9]*(?:[.-][a-z0-9]+)+)\.json$")
MAX_TREE = 12000
MAX_SOURCE = 30 * 1024 * 1024

class GateError(ValueError):
    pass

def need(condition, message):
    if not condition:
        raise GateError(message)

def canonical(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")

def sha256(data):
    return hashlib.sha256(data).hexdigest()

def checked_repo(repo):
    need(type(repo) is str and NAME.fullmatch(repo), "invalid repository name")
    need(all(p not in {".", ".."} for p in repo.split("/")), "invalid repository path")
    return repo

def checked_sha(value):
    need(type(value) is str and SHA.fullmatch(value), "expected exact Git SHA-1")
    return value

def read_policy(root):
    obj = load_json(Path(root)/"policy.json")
    need(set(obj) == {"policyVersion","registryRepository","maintainerIds","productionEnabled","stateBranch","androidCommit","requireImmutableReleases"}, "unexpected registry policy fields")
    need(type(obj["policyVersion"]) is int and obj["policyVersion"] == 1 and obj["registryRepository"] == REGISTRY and obj["stateBranch"] == STATE_BRANCH and obj["androidCommit"] == ANDROID_COMMIT,"registry policy identity mismatch")
    ids = obj["maintainerIds"]
    need(type(ids) is list and len(ids)>0 and len(ids)==len(set(ids)) and all(type(x) is str and id_string(x)==x for x in ids),"invalid maintainer IDs")
    need(type(obj["productionEnabled"]) is bool and type(obj["requireImmutableReleases"]) is bool,"invalid policy switches")
    return obj

def pages(api,path, limit=1000):
    sep="&" if "?" in path else "?"
    all_items=[]
    for page in range(1, 12):
        items=api.json("GET",f"{path}{sep}per_page=100&page={page}")
        need(type(items) is list,"paginated response is not an array")
        all_items.extend(items)
        need(len(all_items)<=limit,"pagination limit exceeded")
        if len(items)<100:
            return all_items
    raise GateError("too many API pages")

def repo_metadata(api, repo, expected_id=None, *, public=True):
    repo=checked_repo(repo)
    d=api.json("GET",f"/repos/{repo}")
    need(type(d) is dict and d.get("full_name")==repo, "repository name does not exactly match API identity (rename requires review)")
    if expected_id is not None:
        need(id_string(d.get("id"))==id_string(expected_id),"repository ID mismatch")
    need(d.get("archived") is False and d.get("disabled") is not True,"repository unavailable")
    if public:
        need(d.get("private") is False,"official catalog requires public source repository")
    owner=d.get("owner",{})
    need(type(owner) is dict and id_string(owner.get("id")) and type(owner.get("login")) is str, "owner identity absent")
    need(owner["login"]==repo.split("/")[0],"owner mismatch")
    return d

def tag_commit(api, repo, tag):
    from publisher import resolve_tag
    return checked_sha(resolve_tag(api,checked_repo(repo),tag))

def tree(api,repo,commit):
    c=api.json("GET",f"/repos/{checked_repo(repo)}/git/commits/{checked_sha(commit)}")
    need(c.get("sha")==commit,"fixed commit not found")
    t=checked_sha(c.get("tree",{}).get("sha"))
    data=api.json("GET",f"/repos/{repo}/git/trees/{t}?recursive=1")
    need(data.get("sha")==t and data.get("truncated") is False and type(data.get("tree")) is list,"incomplete repository tree")
    rows=data["tree"]
    need(len(rows)<=MAX_TREE,"repository tree too large")
    entries={}
    for item in rows:
        p=item.get("path")
        need(type(p) is str and len(p)<=1024 and p not in entries,"duplicate/invalid tree path")
        entries[p]=item
    return entries

def blob(api,repo,item,maximum=256*1024):
    need(item.get("type")=="blob" and item.get("mode")=="100644","only non-executable regular data files allowed")
    sh=checked_sha(item.get("sha"))
    expected=item.get("size")
    need(type(expected) is int and 0<=expected<=maximum,"blob size exceeds policy")
    obj=api.json("GET",f"/repos/{checked_repo(repo)}/git/blobs/{sh}")
    need(obj.get("sha")==sh and obj.get("encoding")=="base64" and obj.get("size")==expected,"unexpected blob response")
    raw=base64.b64decode("".join(obj["content"].split()),validate=True)
    need(len(raw)==expected and hashlib.sha1(f"blob {len(raw)}".encode()+b"\0"+raw).hexdigest()==sh,"Git blob digest mismatch")
    return raw

def read_blob_at(api,repo,commit,path,maximum=256*1024):
    entries=tree(api,repo,commit)
    need(path in entries,"approved source file missing")
    return blob(api,repo,entries[path],maximum)

def fixed_source(api,repo,commit,outdir):
    """Only exact tree/whitelisted data; every file regular and non-executable."""
    root=Path(outdir)
    need(not root.exists() or (root.is_dir() and not root.is_symlink() and not any(root.iterdir())), "source output must be fresh/empty")
    root.mkdir(parents=True,exist_ok=True)
    tr=tree(api,repo,commit)
    for required in ("theme.json","README.md","LICENSE"):
        need(required in tr, f"required repository file absent: {required}")
    docs={n:blob(api,repo,tr[n],256*1024) for n in ("theme.json","README.md","LICENSE")}
    need(docs["LICENSE"].decode("utf-8",errors="strict").strip() and docs["README.md"].decode("utf-8",errors="strict").strip(),"README/LICENSE empty")
    project_file=root.parent/"theme.json"
    need(not project_file.exists(),"project manifest output already exists")
    project_file.write_bytes(docs["theme.json"])
    project=validate("theme-project",load_json(project_file))
    required={"global.json","home.json","diary/day-header.json","diary/entry.json"}
    found={}; total=0; case=set()
    for p,item in tr.items():
        if not p.startswith("src/"):
            continue
        rel=p[4:]
        if item.get("type")=="tree":
            need(rel in {"diary","assets"} and item.get("mode")=="040000","unsupported source subdirectory")
            continue
        pathcheck(rel)
        need(rel not in {"manifest.json","manifest.sig"},"manifest/signature supplied by author")
        need(rel.casefold() not in case,"case-collision source file")
        case.add(rel.casefold())
        maxsize=256*1024 if rel.endswith(".json") else MAX_SOURCE
        raw=blob(api,repo,item,maxsize)
        total+=len(raw);need(total<=MAX_SOURCE and len(found)<98,"source payload budget exceeded")
        target=root.joinpath(*rel.split("/"))
        target.parent.mkdir(exist_ok=True,parents=True)
        need(not target.exists(),"duplicate source target")
        target.write_bytes(raw);found[rel]=sha256(raw)
    need(required<=found.keys(),"all four theme templates required")
    payload=files_under(root)
    validate_native_assets(payload)
    need({n:sha256(v) for n,v in payload.items()}==found,"source changed after retrieval")
    return project,found

def request_path(key):
    need(type(key) is str and key.count("@")==1,"use existing themeId@version")
    th,ver=key.split("@")
    path=f"requests/{th}/{ver}.json"
    m=VERSION_PATH.fullmatch(path)
    need(m and int(ver)<=2147483647 and not th.startswith("builtin."),"invalid request key")
    return path

def request_key(request):
    return f'{request["themeId"]}@{request["version"]}'

def path_matches(path, obj):
    v=VERSION_PATH.fullmatch(path);r=REGISTRATION_PATH.fullmatch(path)
    if v:
        validate("version-request",obj)
        need(v.group(1)==obj["themeId"] and int(v.group(2))==obj["version"],"request path differs from signed identity")
        return "version"
    if r:
        validate("registration-request",obj)
        need(r.group(1)==obj["githubUserId"] and r.group(2)==obj["themeId"],"registration path differs from identity")
        return "registration"
    raise GateError("unsupported request path")

def _owner(repo):
    o=repo["owner"]
    return {"id":id_string(o["id"]),"login":o["login"]}

def static_version(root, req, actor_id, repo, commit, project=None):
    """Unprivileged gate: do not claim live collaborator write authorization."""
    cat=load_registry(root)
    actor=id_string(actor_id)
    d=cat.developers.get(actor);t=cat.themes.get(req["themeId"])
    need(d is not None and d["status"]=="active" and t is not None and t["status"]=="active","developer/theme authorization not active")
    need(actor in t["authorizedDeveloperIds"],"developer not authorized for theme")
    need(req["repositoryId"]==id_string(repo["id"])==t["repositoryId"],"repo ID mismatch")
    need(req["repositoryFullName"]==repo["full_name"]==t["repositoryFullName"],"repo name mismatch; update registration first")
    need(t["repositoryOwnerId"]==id_string(repo["owner"]["id"]),"repository transferred")
    need(req["sourceCommit"]==commit,"source tag moved")
    if project is not None:
        validate_project_for_request(project,req,d,t)
    return d,t

def pull(api, repo, pr_number):
    need(type(pr_number) is int and pr_number>0,"invalid pull number")
    p=api.json("GET",f"/repos/{checked_repo(repo)}/pulls/{pr_number}")
    need(p.get("number")==pr_number and p.get("base",{}).get("ref")=="main" and p.get("base",{}).get("repo",{}).get("full_name")==repo,"PR not against trusted main")
    need(type(p.get("user")) is dict and p["user"].get("type")=="User","PR author must be GitHub user")
    id_string(p["user"].get("id"))
    return p

def pr_request(api,repo,pr, temp_file, *, public_api=None):
    """Read PR blob by exact head tree; no head checkout, no raw_url execution."""
    changes=pages(api,f"/repos/{repo}/pulls/{pr['number']}/files",200)
    need(len(changes)==1,"each registry application PR must add just one request")
    item=changes[0];path=item.get("filename")
    need(type(path) is str and item.get("status")=="added" and (VERSION_PATH.fullmatch(path) or REGISTRATION_PATH.fullmatch(path)), "only a new request JSON may be submitted")
    head=pr.get("head",{});head_repo=head.get("repo",{}).get("full_name")
    checked_repo(head_repo);head_sha=checked_sha(head.get("sha"))
    source=public_api if public_api is not None and head_repo!=repo else api
    entries=tree(source,head_repo,head_sha)
    need(path in entries and entries[path].get("sha")==item.get("sha"),"PR blob differs from actual head tree")
    raw=blob(source,head_repo,entries[path],64*1024)
    Path(temp_file).write_bytes(raw)
    obj=load_json(temp_file)
    typ=path_matches(path,obj)
    return path,obj,raw,typ

def current_permission(api,repo,user):
    """API-confirmed role, never inferred from display name. Repo owner can be proven by repo metadata."""
    need(type(user) is dict and user.get("type")=="User","invalid user")
    real=api.json("GET",f"/users/{quote(user['login'],safe='')}")
    need(id_string(real.get("id"))==id_string(user["id"]) and real.get("login")==user["login"],"requester identity changed")
    role=api.json("GET",f"/repos/{checked_repo(repo)}/collaborators/{quote(user['login'],safe='')}/permission")
    need(id_string(role.get("user",{}).get("id"))==id_string(user["id"]),"permission response user mismatch")
    return role.get("permission") in {"admin","write","maintain"}

def approved_pr(api, repo, commit, policy, *, actor_id=None, manual=False):
    """Only a real merge to main, merged by allowlisted maintainer, and approved exact head."""
    candidates=api.json("GET",f"/repos/{checked_repo(repo)}/commits/{checked_sha(commit)}/pulls")
    need(type(candidates) is list,"cannot resolve commit PR")
    nums=[x["number"] for x in candidates if x.get("base",{}).get("ref")=="main" and x.get("merge_commit_sha")==commit]
    need(len(set(nums))==1,"exact merge commit is not associated to one approved main PR")
    p=pull(api,repo,nums[0]);need(p.get("merged") is True and p.get("state")=="closed" and p.get("merge_commit_sha")==commit and p.get("merged_at"),"PR not actually merged")
    maint=set(policy["maintainerIds"])
    need(id_string(p.get("merged_by",{}).get("id")) in maint,"PR merge not performed by current trusted maintainer")
    if id_string(p["user"]["id"]) in maint and manual:
        need(actor_id in maint,"maintainer-owned request needs explicit trusted manual dispatch")
    else:
        reviews=pages(api,f"/repos/{repo}/pulls/{p['number']}/reviews",1000)
        effective={}
        for r in sorted(reviews,key=lambda x:x.get("id",0)):
            user=r.get("user",{});rid=str(user.get("id",""))
            if rid in maint and rid!=id_string(p["user"]["id"]) and r.get("state") in {"APPROVED","CHANGES_REQUESTED","DISMISSED"}:
                effective[rid]=r
        need(any(r.get("state")=="APPROVED" and r.get("commit_id")==p["head"]["sha"] for r in effective.values()),"no current maintainer approval of exact PR head")
        need(not any(r.get("state")=="CHANGES_REQUESTED" for r in effective.values()),"maintainer requested changes")
    return p

def current_main(api,repo):
    d=api.json("GET",f"/repos/{checked_repo(repo)}/git/ref/heads/main")
    need(d.get("object",{}).get("type")=="commit","trusted main lacks commit")
    return checked_sha(d["object"]["sha"])

def ancestor(api,repo,ancestor_sha,main_sha):
    d=api.json("GET",f"/repos/{checked_repo(repo)}/compare/{checked_sha(ancestor_sha)}...{checked_sha(main_sha)}")
    need(d.get("status") in {"ahead","identical"} and d.get("merge_base_commit",{}).get("sha")==ancestor_sha,"approved commit no longer reachable from main")

def live_records(api,repo,main_sha,target):
    """Fetch only public control-plane records from trusted main data tree."""
    target=Path(target);target.mkdir(parents=True,exist_ok=True)
    entries=tree(api,repo,main_sha)
    wanted=["policy.json"]+[p for p,d in entries.items() if re.fullmatch(r"(?:developers|themes)/[A-Za-z0-9_.-]+\.json",p) and d.get("type")=="blob"]
    need(len(wanted)<3000 and all(p in entries for p in wanted),"registry data size/missing policy")
    for p in wanted:
        f=target.joinpath(*p.split("/"));f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(blob(api,repo,entries[p],128*1024))
    for d in ("developers","themes"):
        (target/d).mkdir(exist_ok=True)
    return read_policy(target),load_registry(target)
