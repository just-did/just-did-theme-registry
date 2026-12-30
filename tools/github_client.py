"""Minimal GitHub REST transport; credentials never follow asset redirects."""
import base64, json, re, time
from pathlib import Path
from urllib.parse import urlsplit, urljoin, quote
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, padding

API="api.github.com"
UPLOAD="uploads.github.com"
ASSET_HOSTS={"objects.githubusercontent.com","release-assets.githubusercontent.com","github-releases.githubusercontent.com"}
MAX_RESPONSE=40*1024*1024
REPO=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")

class APIError(RuntimeError):
    def __init__(self,status,reason="GitHub API request failed"):
        self.status=status
        super().__init__(f"{reason} (HTTP {status})")

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def repo_path(repo):
    if not isinstance(repo,str) or not REPO.fullmatch(repo):raise ValueError("invalid GitHub repository")
    return "/repos/"+"/".join(quote(x,safe="") for x in repo.split("/"))

def _host(url):
    p=urlsplit(url)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.port not in (None,443) or p.fragment:
        raise ValueError("unsafe GitHub HTTPS URL")
    if any(ord(c)<32 or ord(c)==127 for c in url) or "\\" in url:
        raise ValueError("unsafe URL characters")
    return p.hostname

class GitHubClient:
    def __init__(self, token=None, *, opener=None, timeout=30):
        if token is not None and (not isinstance(token,str) or not token or any(ord(c)<33 or ord(c)>126 for c in token)):
            raise ValueError("invalid credential")
        self._token=token
        self._opener=opener or build_opener(NoRedirect())
        self.timeout=timeout

    def bytes(self,method,path,body=None,*,headers=None):
        method=method.upper()
        if method not in {"GET","POST","PATCH","DELETE","PUT"}:raise ValueError("unsupported HTTP method")
        if not isinstance(path,str):raise ValueError("invalid path")
        if path.startswith("/") and not path.startswith("//"):url="https://"+API+path
        else:url=path
        origin=_host(url)
        if origin not in {API,UPLOAD} and not (self._token is None and method=="GET" and origin in ASSET_HOSTS|{"github.com"}):
            raise ValueError("untrusted GitHub endpoint")
        if origin==UPLOAD and method!="POST":raise ValueError("invalid uploads method")
        if method!="GET" and self._token is None:raise ValueError("mutating request requires credential")
        if method=="GET" and body is not None:raise ValueError("GET cannot carry body")
        hdr={"Accept":"application/vnd.github+json","User-Agent":"JustDid-theme-registry","X-GitHub-Api-Version":"2022-11-28"}
        for k,v in (headers or {}).items():
            if k.lower() not in {"accept","content-type","if-match","if-none-match"}:raise ValueError("unsupported request header")
            if not isinstance(v,str) or "\r" in v or "\n" in v:raise ValueError("invalid header")
            hdr[k]=v
        if self._token is not None:hdr["Authorization"]="Bearer "+self._token
        if body is not None and not isinstance(body,bytes):
            body=json.dumps(body,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
            hdr.setdefault("Content-Type","application/json")
        for _ in range(6):
            request=Request(url,data=body,headers=hdr,method=method)
            try:
                response=self._opener.open(request,timeout=self.timeout)
            except HTTPError as exc:
                response=exc
            except (URLError,TimeoutError,OSError):
                raise APIError(0,"GitHub transport failed") from None
            with response:
                status=response.getcode()
                if status in (301,302,303,307,308):
                    target=urljoin(url,response.headers.get("Location",""))
                    try:host=_host(target)
                    except ValueError:raise APIError(status,"Unsafe GitHub redirect") from None
                    if method!="GET" or host not in ASSET_HOSTS:
                        raise APIError(status,"Unexpected GitHub redirect")
                    # Never forward Authorization, cookies or API precondition headers.
                    hdr={"Accept":"application/octet-stream","User-Agent":"JustDid-theme-registry"}
                    url=target
                    continue
                if not 200<=status<300 or (method=="GET" and status!=200):
                    # Never emit headers, URL query, request/response body or upstream diagnostics.
                    raise APIError(status)
                raw=response.read(MAX_RESPONSE+1)
                if len(raw)>MAX_RESPONSE:raise APIError(status,"GitHub response exceeds limit")
                return raw
        raise APIError(0,"Too many GitHub redirects")

    def json(self,method,path,body=None,*,headers=None):
        raw=self.bytes(method,path,body,headers=headers)
        if not raw:return None
        try:return json.loads(raw.decode("utf-8"))
        except (ValueError,UnicodeError):raise APIError(0,"Invalid GitHub JSON response") from None

    def revoke(self):
        try:
            if self._token:self.bytes("DELETE","/installation/token")
        finally:self._token=None

def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

def app_jwt(client_id,pem_path,*,now=None):
    if not isinstance(client_id,(str,int)) or not re.fullmatch(r"[A-Za-z0-9]{1,80}",str(client_id)):
        raise ValueError("invalid GitHub App client ID")
    now=int(time.time() if now is None else now)
    with Path(pem_path).open("rb") as f:raw=f.read(64*1024+1)
    if len(raw)>64*1024:raise ValueError("invalid GitHub App key")
    key=serialization.load_pem_private_key(raw,password=None)
    if not isinstance(key,rsa.RSAPrivateKey) or key.key_size<2048:raise ValueError("RSA-2048+ key required")
    header=_b64(b'{"alg":"RS256","typ":"JWT"}')
    payload=_b64(json.dumps({"iat":now-60,"exp":now+540,"iss":str(client_id)},separators=(",",":")).encode("ascii"))
    msg=(header+"."+payload).encode("ascii")
    return msg.decode("ascii")+"."+_b64(key.sign(msg,padding.PKCS1v15(),hashes.SHA256()))

def app_installation_client(client_id,pem_path,repo_full_name,expected_repo_id,contents="write"):
    if contents not in ("read","write"):raise ValueError("invalid contents access")
    if type(expected_repo_id) not in (int,str) or not re.fullmatch(r"[1-9][0-9]{0,19}",str(expected_repo_id)):
        raise ValueError("invalid repository ID")
    repo_id=int(expected_repo_id);path=repo_path(repo_full_name)
    jwt=GitHubClient(app_jwt(client_id,pem_path))
    installation=jwt.json("GET",path+"/installation")
    iid=installation.get("id") if isinstance(installation,dict) else None
    if type(iid) is not int or iid<=0:raise ValueError("invalid repository installation")
    token_response=jwt.json("POST",f"/app/installations/{iid}/access_tokens",{"repository_ids":[repo_id],"permissions":{"contents":contents}})
    # No JWT or response secret survives in the returned client.
    jwt._token=None
    token=token_response.get("token") if isinstance(token_response,dict) else None
    client=GitHubClient(token)
    try:
        if not token:raise ValueError("missing installation token")
        permissions=token_response.get("permissions",{})
        if not isinstance(permissions,dict) or permissions.get("contents")!=contents or any(k not in ("contents","metadata") or (k=="metadata" and v!="read") for k,v in permissions.items()):
            raise ValueError("installation permission scope mismatch")
        repos=client.json("GET","/installation/repositories?per_page=100")
        entries=repos.get("repositories",[]) if isinstance(repos,dict) else []
        if repos.get("total_count")!=1 or len(entries)!=1 or str(entries[0].get("id"))!=str(repo_id) or entries[0].get("full_name","").casefold()!=repo_full_name.casefold():
            raise ValueError("installation repository scope mismatch")
        return client
    except BaseException:
        try:client.revoke()
        except Exception:pass
        raise
