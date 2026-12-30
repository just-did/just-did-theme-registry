"""Pure, offline control-plane validation. Never fetches GitHub, writes records, or signs packages."""
from __future__ import annotations

import json
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from jsonschema import Draft202012Validator, FormatChecker, SchemaError

SPEC = Path(__file__).resolve().parents[1] / "spec"
MAX_JSON_BYTES = 256 * 1024
MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 20000
KINDS = frozenset({"theme-project", "developer", "theme-registry", "version-request", "registration-request"})
ID_RE = re.compile(r"[1-9][0-9]{0,19}")
THEME_ID_RE = re.compile(r"(?!builtin\.)[a-z][a-z0-9]*(?:[.-][a-z0-9]+)+")
LOGIN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
TAG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
SHA_RE = re.compile(r"[a-f0-9]{40}")
STATUSES = frozenset({"active", "suspended", "revoked"})


class RegistryError(ValueError):
    """A malformed, stale, unauthorized, or conflicting control-plane record."""


def _require(ok: bool, message: str):
    if not ok:
        raise RegistryError(message)


def _unique_object(pairs):
    result = {}
    for k, v in pairs:
        _require(k not in result, f"duplicate JSON key: {k}")
        result[k] = v
    return result


def _reject_constant(value):
    raise RegistryError(f"non-finite JSON value: {value}")


def _check_tree(data):
    nodes = 0

    def visit(v, depth):
        nonlocal nodes
        nodes += 1
        _require(nodes <= MAX_JSON_NODES and depth <= MAX_JSON_DEPTH, "JSON structural budget exceeded")
        if isinstance(v, dict):
            for k, value in v.items():
                _require(type(k) is str, "JSON object keys must be strings")
                visit(k, depth + 1)
                visit(value, depth + 1)
        elif isinstance(v, list):
            for x in v:
                visit(x, depth + 1)
        elif type(v) is str:
            try:
                v.encode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise RegistryError("invalid Unicode scalar") from exc
            _require(not any(unicodedata.category(c) in ("Cc", "Cf") for c in v), "control/format character prohibited")
        elif type(v) is int:
            _require(-2147483648 <= v <= 2147483647, "JSON integer outside control-plane range")
        elif v is None or type(v) is bool:
            pass
        else:
            raise RegistryError("control-plane JSON accepts no floating-point or non-JSON types")

    visit(data, 0)


def load_json(path) -> dict:
    """Read a bounded strict UTF-8 object; reject duplicate keys, BOM, floats and unsafe scalar text."""
    p = Path(path)
    try:
        with p.open("rb") as f:
            raw = f.read(MAX_JSON_BYTES + 1)
        _require(0 < len(raw) <= MAX_JSON_BYTES, "JSON file is empty or too large")
        data = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
    except RegistryError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise RegistryError(f"invalid JSON file: {p.name}") from exc
    _require(type(data) is dict, "JSON root must be an object")
    _check_tree(data)
    return data


def _schema(kind):
    _require(kind in KINDS, f"unsupported schema kind: {kind}")
    try:
        # JSONSchema is bundled with this local runtime / explicitly required by CI.
        schema = json.loads((SPEC / f"{kind}-v1.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema, format_checker=FormatChecker())
    except (OSError, ValueError, SchemaError) as exc:
        raise RegistryError(f"unavailable registry schema: {kind}") from exc


def id_string(value) -> str:
    """Canonical digit string. Only actual API integer/string IDs are accepted; no float/bool."""
    _require(type(value) in (int, str), "GitHub numeric ID required")
    result = str(value)
    _require(ID_RE.fullmatch(result) is not None, "invalid GitHub numeric ID")
    return result


def _valid_login(value):
    return type(value) is str and LOGIN_RE.fullmatch(value) is not None


def _repo_parts(value):
    _require(type(value) is str and value.count("/") == 1, "invalid repositoryFullName")
    owner, repo = value.split("/")
    _require(_valid_login(owner) and REPO_RE.fullmatch(repo) is not None and repo not in (".", ".."),
             "invalid repositoryFullName")
    return owner, repo


def _valid_tag(value):
    if type(value) is not str or TAG_RE.fullmatch(value) is None:
        return False
    if ".." in value or "//" in value or value.endswith(("/", ".")):
        return False
    return all(not x.startswith(".") and not x.endswith(".lock") for x in value.split("/"))


def _theme_id(value):
    _require(type(value) is str and 3 <= len(value) <= 80 and THEME_ID_RE.fullmatch(value) is not None,
             "invalid/reserved theme ID")
    return value


def validate(kind, data) -> dict:
    """Validate schema and additional canonical/scope constraints; return original validated object."""
    _require(type(data) is dict, "JSON root must be an object")
    _check_tree(data)
    validator = _schema(kind)
    errors = sorted(validator.iter_errors(data), key=lambda err: (str(err.json_path), err.message))
    if errors:
        err = errors[0]
        raise RegistryError(f"{kind} {err.json_path}: {err.message}")
    for key in ("name", "author", "description", "displayName", "displayVersion"):
        if key in data:
            text = data[key]
            _require(text == text.strip() and bool(text.strip()), f"{key} must be nonblank and trimmed")
    for key in ("id", "themeId"):
        if key in data:
            _theme_id(data[key])
    for key in ("githubUserId", "repositoryId", "repositoryOwnerId"):
        if key in data:
            _require(id_string(data[key]) == data[key], f"{key} must be a canonical string")
    if "githubLogin" in data:
        _require(_valid_login(data["githubLogin"]), "invalid githubLogin")
    if "repositoryFullName" in data:
        _repo_parts(data["repositoryFullName"])
    if kind == "theme-registry":
        _require(not (data["kind"] == "community" and data["themeId"].startswith("justdid.")),
                 "community cannot occupy the justdid.* namespace")
        for uid in data["authorizedDeveloperIds"]:
            _require(id_string(uid) == uid, "authorized developer IDs must be canonical strings")
    if kind == "registration-request":
        _require(not data["themeId"].startswith("justdid."), "community registration cannot occupy justdid.*")
    if kind == "version-request":
        _require(_valid_tag(data["sourceTag"]), "invalid sourceTag")
        _require(SHA_RE.fullmatch(data["sourceCommit"]) is not None, "sourceCommit must be full lowercase SHA-1")
    if kind == "theme-project":
        caps = set(data["requiredCapabilities"])
        _require("diary.dynamic.v1" in caps, "diary.dynamic.v1 required")
        _require("assets.variant.v1" not in caps or {"assets.local.v1", "layout.visual.v2"} <= caps,
                 "assets.variant.v1 requires assets.local.v1 and layout.visual.v2")
    return data


def _regular_record(path: Path, directory: Path):
    try:
        st = path.lstat()
        reparse = bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
        return path.resolve().parent == directory.resolve() and stat.S_ISREG(st.st_mode) and not path.is_symlink() and not reparse
    except OSError:
        return False


@dataclass(frozen=True)
class RegistryCatalog:
    developers: dict[str, dict]
    themes: dict[str, dict]


def load_registry(root) -> RegistryCatalog:
    """Load flat registry records with filename/ID binding, uniqueness and valid developer references."""
    root = Path(root).resolve()
    output = {}
    for dirname, kind, id_key in (
        ("developers", "developer", "githubUserId"),
        ("themes", "theme-registry", "themeId"),
    ):
        directory = root / dirname
        _require(directory.is_dir() and directory.resolve().parent == root and not directory.is_symlink(),
                 f"invalid registry directory: {dirname}")
        records = {}
        seen_names = set()
        for path in sorted(directory.iterdir(), key=lambda p: p.name):
            if path.suffix.lower() != ".json":
                continue
            _require(_regular_record(path, directory), f"not a regular registry record: {path.name}")
            _require(path.suffix == ".json", "registry filename extension must be .json")
            record = validate(kind, load_json(path))
            ident = record[id_key]
            _require(path.name == ident + ".json", f"filename does not match {id_key}: {path.name}")
            _require(ident not in records and path.name.casefold() not in seen_names, f"duplicate registry ID: {ident}")
            records[ident] = record
            seen_names.add(path.name.casefold())
        output[dirname] = records
    developers, themes = output["developers"], output["themes"]
    logins = set()
    for d in developers.values():
        login = d["githubLogin"].casefold()
        _require(login not in logins, f"duplicate developer login: {d['githubLogin']}")
        logins.add(login)
    repositories = set()
    full_names = set()
    for t in themes.values():
        _require(set(t["authorizedDeveloperIds"]) <= developers.keys(), f"unknown authorized developer in {t['themeId']}")
        rid, full = t["repositoryId"], t["repositoryFullName"].casefold()
        _require(rid not in repositories and full not in full_names, f"repository already bound: {t['themeId']}")
        repositories.add(rid)
        full_names.add(full)
    return RegistryCatalog(developers, themes)


def _active_developer(catalog, actor_id):
    actor = id_string(actor_id)
    record = catalog.developers.get(actor)
    _require(record is not None and record["status"] == "active", "actor is not an active registered developer")
    return actor, record


def _repo_identity(actual_repo_id, actual_owner, actual_repo_full_name, current_user_has_write):
    _require(current_user_has_write is True, "current authenticated actor lacks repository write permission")
    rid = id_string(actual_repo_id)
    _require(isinstance(actual_owner, Mapping) and "id" in actual_owner and "login" in actual_owner,
             "actual GitHub owner ID/login required")
    oid = id_string(actual_owner["id"])
    owner, _ = _repo_parts(actual_repo_full_name)
    _require(_valid_login(actual_owner["login"]) and owner == actual_owner["login"],
             "current repository owner/login mismatch")
    return rid, oid, actual_repo_full_name


def authorize_registration(root, request, actor_id, actual_repo_id, actual_owner, current_user_has_write, *,
                           actual_repo_full_name) -> dict:
    """Check registration eligibility, return API-bound record proposal; no record is written or approved automatically."""
    request = validate("registration-request", request)
    catalog = load_registry(root)
    actor, developer = _active_developer(catalog, actor_id)
    _require(request["githubUserId"] == actor and request["githubLogin"] == developer["githubLogin"],
             "registration applicant identity does not match active developer")
    rid, oid, full = _repo_identity(actual_repo_id, actual_owner, actual_repo_full_name, current_user_has_write)
    _require(request["repositoryId"] == rid and request["repositoryFullName"] == full,
             "registration repository differs from actual API repository")
    _require(request["themeId"] not in catalog.themes, "theme ID already registered")
    _require(not any(t["repositoryId"] == rid or t["repositoryFullName"].casefold() == full.casefold()
                     for t in catalog.themes.values()), "repository already registered")
    return validate("theme-registry", {
        "recordVersion": 1, "themeId": request["themeId"], "kind": "community",
        "repositoryId": rid, "repositoryOwnerId": oid, "repositoryFullName": full,
        "authorizedDeveloperIds": [actor], "status": "active", "description": request["description"],
    })


def _known_versions(installed, theme_id):
    if installed is None:
        return []
    if isinstance(installed, Mapping):
        installed = installed.get(theme_id, ())
    _require(not isinstance(installed, (str, bytes, Mapping)), "installed must contain published integer versions")
    try:
        versions = list(installed)
    except TypeError as exc:
        raise RegistryError("installed must contain published integer versions") from exc
    _require(all(type(v) is int and 1 <= v <= 2147483647 for v in versions), "invalid published version")
    return versions


def authorize_version(root, request, actor_id, actual_repo_id, actual_owner, actual_commit,
                      current_user_has_write, installed=None, *, actual_repo_full_name,
                      actual_source_tag) -> dict:
    """Gate a version request on live API identity/write/tag facts and stored authorization.

    The caller must obtain all actual_* and actor_id from authenticated GitHub API data,
    not from the request. installed may be an iterable of published integer versions or
    a themeId -> versions mapping. The CLI must still query authoritative release state.
    """
    request = validate("version-request", request)
    catalog = load_registry(root)
    actor, _ = _active_developer(catalog, actor_id)
    theme = catalog.themes.get(request["themeId"])
    _require(theme is not None and theme["status"] == "active", "theme is not actively registered")
    _require(actor in theme["authorizedDeveloperIds"], "actor is not authorized for registered theme")
    rid, oid, full = _repo_identity(actual_repo_id, actual_owner, actual_repo_full_name, current_user_has_write)
    _require(request["repositoryId"] == theme["repositoryId"] == rid, "repository ID mismatch")
    _require(theme["repositoryOwnerId"] == oid, "repository ownership changed; reapproval required")
    _require(request["repositoryFullName"] == theme["repositoryFullName"] == full,
             "repository name changed or mismatched; reapproval required")
    _require(type(actual_commit) is str and SHA_RE.fullmatch(actual_commit) is not None
             and actual_commit == request["sourceCommit"], "source tag resolves to a different commit")
    _require(_valid_tag(actual_source_tag) and actual_source_tag == request["sourceTag"],
             "source tag mismatch")
    versions = _known_versions(installed, theme["themeId"])
    _require(not versions or request["version"] > max(versions), "version is duplicated or not monotonic")
    return theme


def validate_project_for_request(project, request, developer, theme) -> dict:
    """Bind pinned repository theme.json metadata to the approved request and registered actors."""
    project = validate("theme-project", project)
    request = validate("version-request", request)
    developer = validate("developer", developer)
    theme = validate("theme-registry", theme)
    _require(developer["status"] == theme["status"] == "active", "developer/theme not active")
    _require(developer["githubUserId"] in theme["authorizedDeveloperIds"], "developer not authorized for theme")
    _require(project["id"] == request["themeId"] == theme["themeId"], "project theme ID mismatch")
    _require(project["version"] == request["version"], "project version mismatch")
    _require(project["displayVersion"] == request["displayVersion"], "project display version mismatch")
    _require(request["repositoryId"] == theme["repositoryId"]
             and request["repositoryFullName"] == theme["repositoryFullName"], "registered source mismatch")
    if theme["kind"] == "community":
        _require(project["author"] == developer["displayName"], "community author must equal registered display name")
    else:
        _require(project["author"] in ("JustDid", developer["displayName"]), "official author must be registered brand or JustDid")
    return project
