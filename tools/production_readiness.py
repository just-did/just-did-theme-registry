#!/usr/bin/env python3
"""Read-only production App and signing-anchor readiness checks.

No installation tokens, repository writes or package signing are performed.
Only a protected central-main workflow_dispatch may access credentials.
"""
import argparse, json, os, re, subprocess, sys, tempfile
from pathlib import Path
from github_client import GitHubClient, app_jwt
from theme_pack import private, loadpub, digest, OFFICIAL_SHA256
from registry_sources import read_policy
from cryptography.hazmat.primitives import serialization

REGISTRY="just-did/just-did-theme-registry"
REGISTRY_ID="1517769456"
OWNER="just-did"
OWNER_ID="317537264"
APP_SLUG="justdid-theme-publisher"
APP_NAME="JustDid Theme Publisher"
WORKFLOW_REF=REGISTRY+"/.github/workflows/production-readiness.yml@refs/heads/main"
SHA=re.compile(r"[0-9a-f]{40}")
ACTOR=re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}")

class ReadinessError(ValueError):
    """Only fixed diagnostic messages; never include upstream response or secrets."""

def require(condition,message):
    if not condition:raise ReadinessError(message)

def git_head(root):
    root=Path(root).resolve()
    try:
        top=subprocess.run(["git","-C",str(root),"rev-parse","--show-toplevel"],check=True,capture_output=True,text=True,timeout=15).stdout.strip()
        require(Path(top).resolve()==root,"working directory is not the registry root")
        return subprocess.run(["git","-C",str(root),"rev-parse","HEAD"],check=True,capture_output=True,text=True,timeout=15).stdout.strip()
    except (subprocess.SubprocessError,OSError,UnicodeError):
        raise ReadinessError("cannot verify checked-out Git HEAD") from None

def validate_context(root,*,env=None,head_reader=git_head):
    env=os.environ if env is None else env
    expected={"GITHUB_ACTIONS":"true","GITHUB_EVENT_NAME":"workflow_dispatch","GITHUB_REPOSITORY":REGISTRY,
              "GITHUB_REPOSITORY_ID":REGISTRY_ID,"GITHUB_REPOSITORY_OWNER":OWNER,"GITHUB_REPOSITORY_OWNER_ID":OWNER_ID,
              "GITHUB_REF":"refs/heads/main","GITHUB_REF_PROTECTED":"true","GITHUB_WORKFLOW_REF":WORKFLOW_REF}
    require(all(env.get(k)==v for k,v in expected.items()),"not the protected central-main readiness workflow")
    actor=env.get("GITHUB_ACTOR","");actor_id=env.get("GITHUB_ACTOR_ID","")
    require(bool(ACTOR.fullmatch(actor)) and env.get("GITHUB_TRIGGERING_ACTOR")==actor,"workflow actor or rerun identity mismatch")
    try:policy=read_policy(root)
    except Exception:raise ReadinessError("registry policy is invalid") from None
    require(actor_id in policy["maintainerIds"],"workflow actor is not a configured maintainer")
    sha=env.get("GITHUB_SHA","")
    require(bool(SHA.fullmatch(sha)) and sha==head_reader(root),"workflow SHA differs from checked-out Git HEAD")
    return {"registryRepository":REGISTRY,"registryRepositoryId":REGISTRY_ID,"registryOwnerId":OWNER_ID,
            "actorId":actor_id,"head":sha,"productionEnabled":policy["productionEnabled"]}

def validate_app_response(info,configured_client_id):
    require(type(info) is dict,"invalid GitHub App metadata")
    require(type(info.get("id")) is int and info["id"]>0,"invalid GitHub App ID")
    require(info.get("client_id")==configured_client_id,"GitHub App client ID does not match configuration")
    require(info.get("slug")==APP_SLUG and info.get("name")==APP_NAME,"GitHub App production identity mismatch")
    owner=info.get("owner")
    require(type(owner) is dict and owner.get("login")==OWNER and str(owner.get("id"))==OWNER_ID and owner.get("type")=="Organization","GitHub App owner identity mismatch")
    require(info.get("permissions")=={"contents":"write","metadata":"read"},"GitHub App permissions must be Contents write and Metadata read only")
    require(type(info.get("events")) is list and info["events"]==[],"GitHub App event subscriptions must be empty")
    public=info.get("public")
    if "public" in info:
        require(type(public) is bool and public,"GitHub App is not publicly installable")
        visibility="public-confirmed"
    else:
        visibility="requires-administrator-confirmation"
    return {"appId":info["id"],"appSlug":APP_SLUG,"appName":APP_NAME,"appOwner":OWNER,"appOwnerId":OWNER_ID,
            "configuredClientIdMatches":True,"permissions":{"contents":"write","metadata":"read"},"events":[],
            "publicInstallability":visibility,"installationRequired":False,"installationTokenCreated":False}

def check_app(root,client_id,pem_path,*,context_reader=validate_context,client_factory=GitHubClient,jwt_factory=app_jwt):
    context=context_reader(root)
    require(type(client_id) is str and bool(re.fullmatch(r"[A-Za-z0-9]{1,80}",client_id)),"invalid configured GitHub App client ID")
    try:
        jwt=jwt_factory(client_id,pem_path)
        client=client_factory(jwt)
        info=client.json("GET","/app")
    except Exception:
        # An exception may contain a credential, arbitrary HTTP body or local secret path.
        raise ReadinessError("GitHub App authentication or metadata lookup failed") from None
    result=validate_app_response(info,client_id)
    return {"reportVersion":1,"kind":"app","status":"passed" if result["publicInstallability"]=="public-confirmed" else "requires-administrator-confirmation",**context,**result}

def check_signing(root,key_path,*,context_reader=validate_context,key_reader=private):
    context=context_reader(root)
    anchor=Path(root)/"tools"/"official-1.der"
    try:
        with anchor.open("rb") as stream:raw=stream.read(4097)
        require(len(raw)<=4096 and digest(raw)==OFFICIAL_SHA256,"official public anchor SHA-256 mismatch")
        public=loadpub(anchor)
        require(public.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)==raw,"official public anchor DER mismatch")
    except ReadinessError:raise
    except Exception:raise ReadinessError("official public anchor cannot be validated") from None
    try:
        key=key_reader(key_path)
        derived=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    except Exception:raise ReadinessError("configured signing key cannot derive P-256 public key") from None
    require(derived==raw and digest(derived)==OFFICIAL_SHA256,"configured signing key does not match official public anchor")
    return {"reportVersion":1,"kind":"signing","status":"passed",**context,"keyId":"official-1",
            "publicKeySha256":OFFICIAL_SHA256,"publicAnchorMatches":True,"themeSigned":False}

def write_report(path,report):
    destination=Path(path)
    destination.parent.mkdir(parents=True,exist_ok=True)
    # Same-directory temporary file, durable content, atomic no-overwrite publication.
    name=None
    try:
        with tempfile.NamedTemporaryFile(mode="wb",prefix=".readiness-",suffix=".tmp",dir=destination.parent,delete=False) as stream:
            name=stream.name
            stream.write((json.dumps(report,ensure_ascii=True,sort_keys=True,indent=2)+"\n").encode("utf-8"))
            stream.flush();os.fsync(stream.fileno())
        os.link(name,destination)
    finally:
        if name is not None:Path(name).unlink(missing_ok=True)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="kind",required=True)
    app=commands.add_parser("app");app.add_argument("--client-id",required=True);app.add_argument("--app-private-key",required=True)
    signing=commands.add_parser("signing");signing.add_argument("--private-key",required=True)
    for c in (app,signing):
        c.add_argument("--root",required=True);c.add_argument("--report",required=True)
    args=parser.parse_args(argv)
    try:
        # No secret files are opened until validation of the runtime context succeeds.
        report=check_app(args.root,args.client_id,args.app_private_key) if args.kind=="app" else check_signing(args.root,args.private_key)
        write_report(args.report,report)
    except ReadinessError as error:
        # Our ReadinessError messages are fixed strings controlled by this module.
        print("Readiness failed:",str(error),file=sys.stderr);return 2
    except Exception:
        print("Readiness failed: configuration, output or validation error",file=sys.stderr);return 2
    print("Readiness",args.kind,report["status"])
    return 0

if __name__=="__main__":sys.exit(main())
