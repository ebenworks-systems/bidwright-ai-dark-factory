import hmac
import itertools
import json
import os
import re
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(APP_DIR, "data"))
STATE_FILE = os.path.join(DATA_DIR, "state.json")

ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VER_PART_RE = re.compile(r"^(0|[1-9][0-9]{0,8})$")
LOCK = threading.RLock()

STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    422: "Unprocessable Entity",
}


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def invalid(message):
    return ApiError(422, "validation_failed", message)


def empty_state():
    return {
        "day": 0,
        "teams": [],
        "deployments": [],
        "callers": [],
        "releases": [],
        "advisories": [],
        "scans": [],
        "exposures": [],
        "plans": [],
        "freezes": [],
        "retired_tokens": [],
        "idempotency": {},
    }


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return empty_state()


FLEET_KEYS = ("deployments", "advisories", "releases", "exposures")


def record_history(state):
    fleet = json.loads(json.dumps({k: state.get(k, []) for k in FLEET_KEYS}))
    history = state.setdefault("history", [])
    floor = history[-1].get("floor", 0) if history else 0
    entry = {"day": state["day"], "floor": floor, "fleet": fleet}
    if history and history[-1]["day"] == state["day"]:
        history[-1] = entry
    else:
        history.append(entry)


def save_state(state):
    record_history(state)
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, separators=(",", ":"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, STATE_FILE)
    dir_fd = os.open(DATA_DIR, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


STATE = load_state()
STATE.setdefault("retired_tokens", [])
STATE.setdefault("idempotency", {})
STATE.setdefault("exposures", [])
STATE.setdefault("freezes", [])
STATE.setdefault("history", [])


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def check_id(value, what):
    if not isinstance(value, str) or not ID_RE.match(value):
        raise invalid(f"{what} is not a valid id")
    return value


def check_token(value, what):
    if not isinstance(value, str) or value == "":
        raise invalid(f"{what} must be a non-empty string")
    return value


def check_keys_optional(obj, required, optional, what):
    if not isinstance(obj, dict):
        raise invalid(f"{what} must be an object")
    extra = set(obj) - set(required) - set(optional)
    missing = set(required) - set(obj)
    if extra:
        raise invalid(f"{what} has unexpected fields: {sorted(extra)}")
    if missing:
        raise invalid(f"{what} is missing fields: {sorted(missing)}")


def check_keys(obj, allowed, what):
    if not isinstance(obj, dict):
        raise invalid(f"{what} must be an object")
    extra = set(obj) - set(allowed)
    missing = set(allowed) - set(obj)
    if extra:
        raise invalid(f"{what} has unexpected fields: {sorted(extra)}")
    if missing:
        raise invalid(f"{what} is missing fields: {sorted(missing)}")


def check_day(value):
    if not is_int(value) or value < 0:
        raise invalid("day must be an integer 0 or more")
    return value


def check_package(value):
    if not isinstance(value, str) or not PKG_RE.match(value):
        raise invalid("package name is not valid")
    return value


ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUM_RE = re.compile(r"^(0|[1-9][0-9]{0,8})$")
WREN_IDENT_RE = re.compile(r"^[0-9A-Za-z-]+$")
HERON_RE = re.compile(
    r"^(?:([0-9]+)!)?([0-9]+(?:\.[0-9]+){0,4})(?:(a|b|rc)([0-9]+)|\.(post|dev)([0-9]+))?$"
)
CRANE_RE = re.compile(r"^(?:([0-9]+):)?([0-9][0-9A-Za-z.+~]*?)(?:-([0-9A-Za-z.+~]+))?$")
CRANE_PART_RE = re.compile(r"^[0-9A-Za-z.+~]+$")
HERON_SUFFIX_ORDER = {"dev": 0, "a": 1, "b": 2, "rc": 3, "none": 4, "post": 5}


def check_ecosystem_value(body):
    if "ecosystem" not in body:
        return "plain"
    value = body["ecosystem"]
    if not isinstance(value, str) or value not in ECOSYSTEMS:
        raise invalid("ecosystem is not a known ecosystem")
    return value


def check_number(text):
    return NUM_RE.match(text) is not None


def digit_runs_ok(text):
    return all(len(run) <= 9 for run in re.findall(r"[0-9]+", text))


def parse_plain(text):
    parts = text.split(".")
    if len(parts) != 3 or not all(check_number(p) for p in parts):
        return None
    return (0, tuple(int(p) for p in parts))


def parse_wren(text):
    build = None
    if "+" in text:
        text, build = text.split("+", 1)
        if not build or not all(WREN_IDENT_RE.match(i) for i in build.split(".")):
            return None
    pre = None
    if "-" in text:
        text, pre = text.split("-", 1)
        if not pre or not all(WREN_IDENT_RE.match(i) for i in pre.split(".")):
            return None
    parts = text.split(".")
    if len(parts) != 3 or not all(check_number(p) for p in parts):
        return None
    if pre is not None:
        for ident in pre.split("."):
            if ident.isdigit() and not check_number(ident):
                return None
    return (tuple(int(p) for p in parts), pre)


def key_wren(parsed):
    core, pre = parsed
    if pre is None:
        return (core, 1, ())
    idents = []
    for ident in pre.split("."):
        if ident.isdigit():
            idents.append((1, int(ident), ""))
        else:
            idents.append((0, 0, ident))
    return (core, 0, tuple(idents))


def parse_heron(text):
    m = HERON_RE.match(text)
    if m is None:
        return None
    epoch = int(m.group(1)) if m.group(1) is not None else 0
    release_text = m.group(2)
    if not all(check_number(p) for p in release_text.split(".")):
        return None
    if m.group(1) is not None and not check_number(m.group(1)):
        return None
    release = tuple(int(p) for p in release_text.split("."))
    if m.group(3) is not None:
        if not check_number(m.group(4)):
            return None
        kind, num = m.group(3), int(m.group(4))
    elif m.group(5) is not None:
        if not check_number(m.group(6)):
            return None
        kind, num = m.group(5), int(m.group(6))
    else:
        kind, num = "none", 0
    return (epoch, release, kind, num)


def key_heron(parsed):
    epoch, release, kind, num = parsed
    trimmed = list(release)
    while trimmed and trimmed[-1] == 0:
        trimmed.pop()
    return (epoch, tuple(trimmed), HERON_SUFFIX_ORDER[kind], num)


def parse_crane(text):
    m = CRANE_RE.match(text)
    if m is None:
        return None
    if m.group(1) is not None and not check_number(m.group(1)):
        return None
    upstream = m.group(2)
    revision = m.group(3)
    if not CRANE_PART_RE.match(upstream) or not digit_runs_ok(upstream):
        return None
    if revision is not None:
        if not CRANE_PART_RE.match(revision) or not digit_runs_ok(revision):
            return None
    epoch = int(m.group(1)) if m.group(1) is not None else 0
    return (epoch, upstream, revision if revision is not None else "0")


def crane_runs(text):
    runs = []
    for m in re.finditer(r"([^0-9]*)([0-9]*)", text):
        if m.group(0) == "":
            break
        runs.append((m.group(1), m.group(2)))
    return runs


def crane_char_key(ch):
    if ch == "~":
        return (0, "")
    if ch.isalpha():
        return (2, ch)
    if ch == ".":
        return (3, "")
    if ch == "+":
        return (4, "")
    return (1, "")


def crane_nondigit_key(text):
    return [crane_char_key(c) for c in text] + [(1, "")]


def crane_compare(a, b):
    ra, rb = crane_runs(a), crane_runs(b)
    for i in range(max(len(ra), len(rb))):
        na, da = ra[i] if i < len(ra) else ("", "")
        nb, db = rb[i] if i < len(rb) else ("", "")
        ka, kb = crane_nondigit_key(na), crane_nondigit_key(nb)
        if ka != kb:
            return -1 if ka < kb else 1
        va, vb = int(da) if da else 0, int(db) if db else 0
        if va != vb:
            return -1 if va < vb else 1
    return 0


class CraneKey:
    __slots__ = ("epoch", "upstream", "revision")

    def __init__(self, parsed):
        self.epoch, self.upstream, self.revision = parsed

    def _cmp(self, other):
        if self.epoch != other.epoch:
            return -1 if self.epoch < other.epoch else 1
        c = crane_compare(self.upstream, other.upstream)
        if c != 0:
            return c
        return crane_compare(self.revision, other.revision)

    def __lt__(self, other):
        return self._cmp(other) < 0

    def __eq__(self, other):
        return self._cmp(other) == 0

    def __gt__(self, other):
        return self._cmp(other) > 0


PARSERS = {"plain": parse_plain, "wren": parse_wren, "heron": parse_heron, "crane": parse_crane}


def parse_version(ecosystem, value):
    if not isinstance(value, str) or len(value) > 64:
        raise invalid("version is not a valid version of this ecosystem")
    parsed = PARSERS[ecosystem](value)
    if parsed is None:
        raise invalid("version is not a valid version of this ecosystem")
    return parsed


def version_key(ecosystem, parsed):
    if ecosystem == "plain":
        return parsed
    if ecosystem == "wren":
        return key_wren(parsed)
    if ecosystem == "heron":
        return key_heron(parsed)
    return CraneKey(parsed)


def compare_versions(ecosystem, a, b):
    ka = version_key(ecosystem, parse_version(ecosystem, a))
    kb = version_key(ecosystem, parse_version(ecosystem, b))
    if ka == kb:
        return 0
    return -1 if ka < kb else 1


def check_version(ecosystem, value):
    parse_version(ecosystem, value)
    return value


def validate_range(item, ecosystem):
    check_keys(item, ["introduced", "fixed"], "range")
    intro = item["introduced"]
    fixed = item["fixed"]
    if intro is not None:
        check_version(ecosystem, intro)
    if fixed is not None:
        check_version(ecosystem, fixed)
    if intro is not None and fixed is not None:
        if compare_versions(ecosystem, intro, fixed) >= 0:
            raise invalid("range introduced must be older than fixed")
    return {"introduced": intro, "fixed": fixed}


def validate_reset(body):
    check_keys(
        body,
        ["teams", "deployments", "feed_token", "scanner_token", "ops_token"],
        "reset body",
    )
    if not isinstance(body["teams"], list):
        raise invalid("teams must be a list")
    if not isinstance(body["deployments"], list):
        raise invalid("deployments must be a list")

    tokens = []
    team_ids = set()
    callers = []
    teams = []
    for item in body["teams"]:
        check_keys(item, ["team_id", "token"], "team")
        team_id = check_id(item["team_id"], "team_id")
        token = check_token(item["token"], "token")
        if team_id in team_ids:
            raise invalid("team_id is repeated")
        team_ids.add(team_id)
        tokens.append(token)
        callers.append({"kind": "team", "team_id": team_id, "token": token})
        teams.append({"team_id": team_id})

    deployments = []
    deployment_ids = set()
    for item in body["deployments"]:
        check_keys(
            item,
            ["deployment_id", "team_id", "criticality", "windows"],
            "deployment",
        )
        deployment_id = check_id(item["deployment_id"], "deployment_id")
        team_id = check_id(item["team_id"], "team_id")
        if deployment_id in deployment_ids:
            raise invalid("deployment_id is repeated")
        if team_id not in team_ids:
            raise invalid("deployment team_id is not a listed team")
        criticality = item["criticality"]
        if not is_int(criticality) or not 1 <= criticality <= 5:
            raise invalid("criticality must be an integer from 1 to 5")
        windows = item["windows"]
        if not isinstance(windows, list) or not windows:
            raise invalid("windows must be a non-empty list")
        if not all(is_int(w) and 0 <= w <= 6 for w in windows):
            raise invalid("windows must hold integers from 0 to 6")
        if len(set(windows)) != len(windows):
            raise invalid("windows must be distinct")
        deployment_ids.add(deployment_id)
        deployments.append(
            {
                "deployment_id": deployment_id,
                "team_id": team_id,
                "criticality": criticality,
                "windows": sorted(windows),
                "packages": [],
                "last_scan_day": None,
            }
        )

    feed_token = check_token(body["feed_token"], "feed_token")
    scanner_token = check_token(body["scanner_token"], "scanner_token")
    ops_token = check_token(body["ops_token"], "ops_token")
    tokens.extend([feed_token, scanner_token, ops_token])
    if len(set(tokens)) != len(tokens):
        raise invalid("tokens must be unique")
    callers.append({"kind": "feed", "token": feed_token})
    callers.append({"kind": "scanner", "token": scanner_token})
    callers.append({"kind": "ops", "token": ops_token})

    state = empty_state()
    state["teams"] = teams
    state["deployments"] = deployments
    state["callers"] = callers
    return state


def authenticate(headers):
    header = headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise ApiError(401, "unauthenticated", "missing or unknown token")
    token = header[len("Bearer "):].strip()
    if not token:
        raise ApiError(401, "unauthenticated", "missing or unknown token")
    for caller in STATE["callers"]:
        if hmac.compare_digest(caller["token"], token):
            return caller
    raise ApiError(401, "unauthenticated", "missing or unknown token")


def require_kind(caller, kinds):
    if caller["kind"] not in kinds:
        raise ApiError(403, "forbidden", "this caller may not make this call")


def read_json(handler):
    length = handler.headers.get("Content-Length")
    try:
        n = int(length) if length is not None else 0
    except ValueError:
        raise invalid("invalid Content-Length")
    raw = handler.rfile.read(n) if n > 0 else b""
    if not raw:
        raise invalid("request body is required")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise invalid("body is not valid JSON")


def read_idempotency_key(handler):
    key = handler.headers.get("Idempotency-Key")
    if key is None or not (1 <= len(key) <= 200):
        raise invalid("Idempotency-Key header must be 1 to 200 characters")
    return key


def error_payload(err):
    return {"error": {"code": err.code, "message": err.message}}


def idempotent(handler, caller, path, body, produce):
    key = read_idempotency_key(handler)
    scope = caller["kind"] + ":" + (caller.get("team_id") or "")
    store_key = scope + "|" + key
    fingerprint = path + "\n" + json.dumps(body, sort_keys=True, separators=(",", ":"))
    with LOCK:
        entry = STATE["idempotency"].get(store_key)
        if entry is not None:
            if entry["fingerprint"] != fingerprint:
                raise ApiError(409, "idempotency_key_reuse", "key reused with a different request")
            return entry["status"], entry["payload"]
        try:
            status, payload = produce()
        except ApiError as err:
            status, payload = err.status, error_payload(err)
        STATE["idempotency"][store_key] = {
            "fingerprint": fingerprint,
            "status": status,
            "payload": payload,
        }
        save_state(STATE)
        return status, payload


def check_stale(day):
    if day < STATE["day"]:
        raise ApiError(409, "stale_time", "day is older than the highest accepted day")


def accept_day(day):
    check_stale(day)


def handle_reset(handler):
    body = read_json(handler)
    new_state = validate_reset(body)
    with LOCK:
        STATE.clear()
        STATE.update(new_state)
        save_state(STATE)
    return 204, None


LIST_KEYS = ("teams", "deployments", "callers", "releases", "advisories", "scans", "exposures", "plans", "freezes", "retired_tokens")


def validate_export(body):
    if not isinstance(body, dict):
        raise invalid("export must be an object")
    expected = set(empty_state())
    if set(body) != expected:
        raise invalid("export has the wrong top-level fields")
    if not is_int(body["day"]) or body["day"] < 0:
        raise invalid("day must be an integer 0 or more")
    for key in LIST_KEYS:
        if not isinstance(body[key], list) or not all(isinstance(x, dict) for x in body[key]):
            raise invalid(f"{key} must be a list of objects")
    if not isinstance(body["idempotency"], dict):
        raise invalid("idempotency must be an object")
    for entry in body["idempotency"].values():
        if not isinstance(entry, dict):
            raise invalid("idempotency entries must be objects")
        if not isinstance(entry.get("fingerprint"), str) or not is_int(entry.get("status")):
            raise invalid("idempotency entry is malformed")
        if not isinstance(entry.get("payload"), (dict, type(None))):
            raise invalid("idempotency payload must be an object or null")
    return body


def handle_export(handler):
    with LOCK:
        exported = {k: v for k, v in STATE.items() if k != "history"}
        return 200, json.loads(json.dumps(exported))


def plainify_packages(node):
    if isinstance(node, list):
        for item in node:
            plainify_packages(item)
    elif isinstance(node, dict):
        if "package" in node and "ecosystem" not in node:
            node["ecosystem"] = "plain"
        for value in node.values():
            plainify_packages(value)


def recorded_days(node, found):
    if isinstance(node, list):
        for item in node:
            recorded_days(item, found)
    elif isinstance(node, dict):
        for key, value in node.items():
            if (key == "day" or key.endswith("_day")) and isinstance(value, int) and not isinstance(value, bool):
                found.append(value)
            else:
                recorded_days(value, found)
    return found


def normalize_stage1_export(body):
    if not isinstance(body, dict):
        return body
    for key in LIST_KEYS:
        body.setdefault(key, [])
        plainify_packages(body[key])
    for release in body.get("releases", []):
        if isinstance(release, dict):
            release.setdefault("requires", [])
    body.setdefault("idempotency", {})
    return body


def handle_import(handler):
    body = validate_export(normalize_stage1_export(read_json(handler)))
    floor = max(recorded_days(body, [body["day"]]))
    with LOCK:
        STATE.clear()
        STATE.update(json.loads(json.dumps(body)))
        STATE["history"] = [
            {
                "day": body["day"],
                "floor": floor,
                "fleet": json.loads(json.dumps({k: body.get(k, []) for k in FLEET_KEYS})),
            }
        ]
        save_state(STATE)
    return 204, None


def handle_tokens(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("ops",))
    body = read_json(handler)
    if not isinstance(body, dict):
        raise invalid("token request must be an object")
    allowed = {"team_id", "role", "feed", "scanner", "token", "day"}
    extra = set(body) - allowed
    if extra:
        raise invalid(f"token request has unexpected fields: {sorted(extra)}")
    named = [k for k in ("team_id", "role", "feed", "scanner") if k in body]
    if len(named) != 1:
        raise invalid("body must name exactly one of role, feed, scanner or team_id")
    check_keys_present = [k for k in ("token", "day") if k not in body]
    if check_keys_present:
        raise invalid(f"token request is missing fields: {check_keys_present}")
    if named[0] == "team_id":
        kind = "team"
        team_id = check_id(body["team_id"], "team_id")
    elif named[0] == "role":
        if body["role"] not in ("feed", "scanner"):
            raise invalid("role must be feed or scanner")
        kind = body["role"]
        team_id = None
    else:
        if body[named[0]] is not True:
            raise invalid(f"{named[0]} must be true")
        kind = named[0]
        team_id = None
    token = check_token(body["token"], "token")
    day = check_day(body["day"])
    path = "/tokens"

    def produce():
        check_stale(day)
        if kind == "team" and not any(t["team_id"] == team_id for t in STATE["teams"]):
            raise ApiError(404, "not_found", "unknown team")
        held = {c["token"] for c in STATE["callers"]} | set(STATE["retired_tokens"])
        if token in held:
            raise ApiError(409, "token_taken", "token is already held or was held")
        STATE["day"] = day
        kept = []
        for c in STATE["callers"]:
            if c["kind"] == kind and (kind != "team" or c.get("team_id") == team_id):
                STATE["retired_tokens"].append(c["token"])
            else:
                kept.append(c)
        entry = {"kind": kind, "token": token}
        if kind == "team":
            entry["team_id"] = team_id
            answer = {"team_id": team_id, "day": day}
        else:
            answer = {"role": kind, "day": day}
        kept.append(entry)
        STATE["callers"] = kept
        save_state(STATE)
        return 200, {"token": answer}

    return idempotent(handler, caller, path, body, produce)


def check_requires(value, ecosystem, package):
    if not isinstance(value, list) or len(value) > 10:
        raise invalid("requires must be a list of up to 10 requirements")
    seen = set()
    out = []
    for item in value:
        if not isinstance(item, dict):
            raise invalid("each requirement must be an object")
        check_keys(item, ["package", "range"], "requirement")
        req_package = check_package(item["package"])
        if req_package == package:
            raise invalid("a release cannot require its own package")
        if req_package in seen:
            raise invalid("a package may be required at most once per release")
        seen.add(req_package)
        if not isinstance(item["range"], dict):
            raise invalid("requirement range must be an object")
        out.append({"package": req_package, "range": validate_range(item["range"], ecosystem)})
    return out


def handle_releases(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("feed",))
    body = read_json(handler)
    check_keys_optional(body, ["package", "version", "day"], ["ecosystem", "requires"], "release")
    ecosystem = check_ecosystem_value(body)
    package = check_package(body["package"])
    check_version(ecosystem, body["version"])
    day = check_day(body["day"])
    requires = check_requires(body.get("requires", []), ecosystem, package)

    def produce():
        with LOCK:
            check_stale(day)
            for r in STATE["releases"]:
                if (r["ecosystem"], r["package"]) == (ecosystem, package) and compare_versions(
                    ecosystem, r["version"], body["version"]
                ) == 0:
                    raise ApiError(409, "already_released", "package and version are already released")
            STATE["day"] = day
            release = {
                "ecosystem": ecosystem,
                "package": package,
                "version": body["version"],
                "day": day,
                "yanked_day": None,
                "requires": requires,
            }
            STATE["releases"].append(release)
            save_state(STATE)
            return 201, {"release": {k: release[k] for k in ("ecosystem", "package", "version", "day", "requires")}}

    return idempotent(handler, caller, "/releases", body, produce)


def handle_yanks(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("feed",))
    body = read_json(handler)
    check_keys_optional(body, ["package", "version", "day"], ["ecosystem"], "yank")
    ecosystem = check_ecosystem_value(body)
    package = check_package(body["package"])
    check_version(ecosystem, body["version"])
    day = check_day(body["day"])

    def produce():
        with LOCK:
            check_stale(day)
            release = None
            for r in STATE["releases"]:
                if (r["ecosystem"], r["package"]) == (ecosystem, package) and compare_versions(
                    ecosystem, r["version"], body["version"]
                ) == 0:
                    release = r
                    break
            if release is None:
                raise ApiError(409, "unknown_release", "package and version are not released")
            if release.get("yanked_day") is not None:
                raise ApiError(409, "already_yanked", "release is already yanked")
            STATE["day"] = day
            release["yanked_day"] = day
            save_state(STATE)
            return 200, {
                "yank": {
                    "ecosystem": release["ecosystem"],
                    "package": release["package"],
                    "version": release["version"],
                    "day": day,
                }
            }

    return idempotent(handler, caller, "/yanks", body, produce)


def handle_advisories(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("feed",))
    body = read_json(handler)
    check_keys_optional(
        body,
        ["advisory_id", "package", "ranges", "severity", "likelihood", "day"],
        ["ecosystem"],
        "advisory",
    )
    advisory_id = check_id(body["advisory_id"], "advisory_id")
    ecosystem = check_ecosystem_value(body)
    package = check_package(body["package"])
    ranges = body["ranges"]
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 10:
        raise invalid("ranges must hold 1 to 10 ranges")
    ranges = [validate_range(r, ecosystem) for r in ranges]
    severity = body["severity"]
    if not is_int(severity) or not 0 <= severity <= 100:
        raise invalid("severity must be an integer from 0 to 100")
    likelihood = body["likelihood"]
    if not is_int(likelihood) or not 0 <= likelihood <= 1000:
        raise invalid("likelihood must be an integer from 0 to 1000")
    day = check_day(body["day"])

    def produce():
        with LOCK:
            check_stale(day)
            if any(a["advisory_id"] == advisory_id for a in STATE["advisories"]):
                raise ApiError(409, "already_exists", "advisory_id is already known")
            STATE["day"] = day
            advisory = {
                "advisory_id": advisory_id,
                "ecosystem": ecosystem,
                "package": package,
                "ranges": ranges,
                "severity": severity,
                "likelihood": likelihood,
                "published_day": day,
                "exploited_day": None,
            }
            STATE["advisories"].append(advisory)
            for d in STATE["deployments"]:
                refresh_exposures(d, day)
            save_state(STATE)
            return 201, {"advisory": dict(advisory)}

    return idempotent(handler, caller, "/advisories", body, produce)


def find_advisory(advisory_id):
    for a in STATE["advisories"]:
        if a["advisory_id"] == advisory_id:
            return a
    raise ApiError(404, "not_found", "unknown advisory")


def handle_advisory_exploited(handler, advisory_id):
    caller = authenticate(handler.headers)
    require_kind(caller, ("feed",))
    check_id(advisory_id, "advisory_id")
    body = read_json(handler)
    check_keys(body, ["day"], "exploited")
    day = check_day(body["day"])
    path = f"/advisories/{advisory_id}/exploited"

    def produce():
        with LOCK:
            adv = find_advisory(advisory_id)
            check_stale(day)
            if adv["exploited_day"] is not None:
                raise ApiError(409, "already_exploited", "advisory is already flagged exploited")
            STATE["day"] = day
            adv["exploited_day"] = day
            save_state(STATE)
            return 200, {"advisory": dict(adv)}

    return idempotent(handler, caller, path, body, produce)


def handle_get_advisory(handler, advisory_id):
    caller = authenticate(handler.headers)
    require_kind(caller, ("ops",))
    check_id(advisory_id, "advisory_id")
    with LOCK:
        adv = find_advisory(advisory_id)
        return 200, {"advisory": dict(adv)}


def find_deployment(deployment_id):
    for d in STATE["deployments"]:
        if d["deployment_id"] == deployment_id:
            return d
    raise ApiError(404, "not_found", "unknown deployment")


def visible_deployment(caller, deployment_id):
    d = find_deployment(deployment_id)
    if caller["kind"] == "team" and d["team_id"] != caller["team_id"]:
        raise ApiError(404, "not_found", "unknown deployment")
    return d


def path_id(value):
    if not isinstance(value, str) or not ID_RE.match(value):
        raise ApiError(404, "not_found", "unknown id in path")
    return value


def check_windows(windows):
    if not isinstance(windows, list) or not windows:
        raise invalid("windows must be a non-empty list")
    if not all(is_int(w) and 0 <= w <= 6 for w in windows):
        raise invalid("windows must hold integers from 0 to 6")
    if len(set(windows)) != len(windows):
        raise invalid("windows must be distinct")
    return sorted(windows)


def check_criticality(value):
    if not is_int(value) or not 1 <= value <= 5:
        raise invalid("criticality must be an integer from 1 to 5")
    return value


def deployment_view(d):
    return {
        "deployment_id": d["deployment_id"],
        "team_id": d["team_id"],
        "criticality": d["criticality"],
        "windows": list(d["windows"]),
        "packages": [dict(p) for p in d["packages"]],
        "last_scan_day": d["last_scan_day"],
    }


def handle_scan(handler, deployment_id):
    caller = authenticate(handler.headers)
    require_kind(caller, ("scanner",))
    path_id(deployment_id)
    find_deployment(deployment_id)
    body = read_json(handler)
    check_keys(body, ["day", "packages"], "scan")
    day = check_day(body["day"])
    packages = body["packages"]
    if not isinstance(packages, list):
        raise invalid("packages must be a list")
    seen = set()
    checked = []
    for item in packages:
        check_keys_optional(item, ["package", "version"], ["ecosystem"], "package")
        ecosystem = check_ecosystem_value(item)
        package = check_package(item["package"])
        check_version(ecosystem, item["version"])
        if (ecosystem, package) in seen:
            raise invalid("a package is listed twice")
        seen.add((ecosystem, package))
        checked.append({"ecosystem": ecosystem, "package": package, "version": item["version"]})
    path = f"/deployments/{deployment_id}/scans"

    def produce():
        check_stale(day)
        for item in checked:
            if not any(
                r["ecosystem"] == item["ecosystem"]
                and r["package"] == item["package"]
                and compare_versions(item["ecosystem"], r["version"], item["version"]) == 0
                for r in STATE["releases"]
            ):
                raise ApiError(409, "unknown_release", "package and version are not released")
        d = find_deployment(deployment_id)
        STATE["day"] = day
        d["packages"] = sorted(checked, key=lambda p: (p["ecosystem"], p["package"]))
        d["last_scan_day"] = day
        refresh_exposures(d, day)
        save_state(STATE)
        return 200, {"deployment": deployment_view(d)}

    return idempotent(handler, caller, path, body, produce)


def handle_get_deployment(handler, deployment_id):
    caller = authenticate(handler.headers)
    require_kind(caller, ("team", "ops"))
    path_id(deployment_id)
    params = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    as_of = as_of_param(params)
    with LOCK:
        check_as_of(as_of)
        if as_of is None:
            d = visible_deployment(caller, deployment_id)
            return 200, {"deployment": deployment_view(d)}
        with as_of_view(as_of):
            d = visible_deployment(caller, deployment_id)
            return 200, {"deployment": deployment_view(d)}


def handle_change(handler, deployment_id):
    caller = authenticate(handler.headers)
    require_kind(caller, ("ops",))
    path_id(deployment_id)
    find_deployment(deployment_id)
    body = read_json(handler)
    if not isinstance(body, dict):
        raise invalid("change must be an object")
    allowed = {"day", "criticality", "windows"}
    extra = set(body) - allowed
    if extra:
        raise invalid(f"change has unexpected fields: {sorted(extra)}")
    if "day" not in body:
        raise invalid("change is missing day")
    if "criticality" not in body and "windows" not in body:
        raise invalid("change must carry criticality or windows")
    day = check_day(body["day"])
    fields = {}
    if "criticality" in body:
        fields["criticality"] = check_criticality(body["criticality"])
    if "windows" in body:
        fields["windows"] = check_windows(body["windows"])
    path = f"/deployments/{deployment_id}/changes"

    def produce():
        check_stale(day)
        d = find_deployment(deployment_id)
        STATE["day"] = day
        d.update(fields)
        save_state(STATE)
        return 200, {"deployment": deployment_view(d)}

    return idempotent(handler, caller, path, body, produce)


def in_ranges(ecosystem, version, ranges):
    for r in ranges:
        intro, fixed = r["introduced"], r["fixed"]
        if intro is not None and compare_versions(ecosystem, version, intro) < 0:
            continue
        if fixed is not None and compare_versions(ecosystem, version, fixed) >= 0:
            continue
        return True
    return False


def running_version(d, ecosystem, package):
    for p in d["packages"]:
        if p["ecosystem"] == ecosystem and p["package"] == package:
            return p["version"]
    return None


def holds(d, adv):
    version = running_version(d, adv["ecosystem"], adv["package"])
    return version is not None and in_ranges(adv["ecosystem"], version, adv["ranges"])


def fix_offset(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def refresh_exposures(d, day):
    current = {a["advisory_id"]: a for a in STATE["advisories"] if holds(d, a)}
    kept = []
    known = set()
    for e in STATE["exposures"]:
        if e["deployment_id"] != d["deployment_id"]:
            kept.append(e)
        elif e["advisory_id"] in current:
            kept.append(e)
            known.add(e["advisory_id"])
    for adv_id, adv in current.items():
        if adv_id not in known:
            kept.append(
                {
                    "deployment_id": d["deployment_id"],
                    "advisory_id": adv_id,
                    "opened_day": day,
                    "fix_by": day + fix_offset(adv["severity"]),
                }
            )
    STATE["exposures"] = kept


def release_requires(ecosystem, package, version):
    for r in STATE["releases"]:
        if (
            r["ecosystem"] == ecosystem
            and r["package"] == package
            and compare_versions(ecosystem, r["version"], version) == 0
        ):
            return r.get("requires", [])
    return []


def via_map(d):
    running = [(p["ecosystem"], p["package"]) for p in d["packages"]]
    running_set = set(running)
    edges = {}
    for p in d["packages"]:
        key = (p["ecosystem"], p["package"])
        targets = set()
        for req in release_requires(p["ecosystem"], p["package"], p["version"]):
            target = (p["ecosystem"], req["package"])
            if target in running_set and target != key:
                targets.add(target)
        edges[key] = targets
    required = set()
    for targets in edges.values():
        required |= targets
    tops = [key for key in running if key not in required]
    reach = {}
    for top in tops:
        seen = {top}
        stack = [top]
        while stack:
            for nxt in edges[stack.pop()]:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        reach[top] = seen
    result = {}
    for key in running:
        result[key] = [top[1] for top in tops if key in reach[top]]
    return result


def exposure_view(e, day):
    adv = find_advisory(e["advisory_id"])
    d = find_deployment(e["deployment_id"])
    via = via_map(d).get((adv["ecosystem"], adv["package"]), [])
    return {
        "deployment_id": e["deployment_id"],
        "advisory_id": e["advisory_id"],
        "ecosystem": adv["ecosystem"],
        "package": adv["package"],
        "version": running_version(d, adv["ecosystem"], adv["package"]),
        "via": via,
        "opened_day": e["opened_day"],
        "fix_by": e["fix_by"],
        "exploited": adv["exploited_day"] is not None and adv["exploited_day"] <= day,
        "overdue": day > e["fix_by"],
    }


def fleet_as_of(day):
    entry = None
    for h in STATE.get("history", []):
        if h["day"] > day:
            break
        entry = h
    view = {"day": day, "freezes": [], "plans": [], "callers": [], "teams": [], "scans": [], "retired_tokens": []}
    if entry is None:
        for k in FLEET_KEYS:
            view[k] = []
    else:
        view.update(json.loads(json.dumps(entry["fleet"])))
    return view


@contextmanager
def as_of_view(day):
    global STATE
    saved = STATE
    STATE = fleet_as_of(day)
    try:
        yield
    finally:
        STATE = saved


def as_of_param(params):
    text = single_query(params, "as_of")
    if text is None:
        return None
    if not re.fullmatch(r"[0-9]{1,9}", text):
        raise invalid("as_of must be an integer day")
    return int(text)


def check_as_of(value):
    if value is None:
        return
    if value > STATE["day"]:
        raise invalid("as_of is later than the highest accepted day")
    history = STATE.get("history", [])
    if history and value < history[-1].get("floor", 0):
        raise invalid("as_of is earlier than the highest day of the imported document")


def single_query(params, name):
    values = params.get(name)
    if values is None:
        return None
    if len(values) != 1:
        raise invalid(f"{name} may appear only once")
    return values[0]


def handle_exposures(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("team", "ops"))
    params = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    deployment_id = single_query(params, "deployment_id")
    limit_text = single_query(params, "limit")
    after_text = single_query(params, "after")
    ecosystem = single_query(params, "ecosystem")
    if ecosystem is not None and ecosystem not in ECOSYSTEMS:
        raise invalid("ecosystem is not a known ecosystem")
    if limit_text is None:
        limit = 100
    else:
        if not re.fullmatch(r"[0-9]{1,4}", limit_text) or not 1 <= int(limit_text) <= 500:
            raise invalid("limit must be an integer from 1 to 500")
        limit = int(limit_text)
    after = None
    if after_text is not None:
        pieces = after_text.split("/")
        if len(pieces) != 2 or not all(ID_RE.match(p) for p in pieces):
            raise invalid("after must be <deployment_id>/<advisory_id>")
        after = (pieces[0], pieces[1])
    as_of = as_of_param(params)
    with LOCK:
        check_as_of(as_of)
        if as_of is None:
            return exposures_page(caller, deployment_id, ecosystem, after, limit)
        with as_of_view(as_of):
            return exposures_page(caller, deployment_id, ecosystem, after, limit)


def exposures_page(caller, deployment_id, ecosystem, after, limit):
    if deployment_id is not None:
        if not ID_RE.match(deployment_id):
            raise ApiError(404, "not_found", "unknown deployment")
        visible_deployment(caller, deployment_id)
    rows = []
    for e in STATE["exposures"]:
        d = find_deployment(e["deployment_id"])
        if caller["kind"] == "team" and d["team_id"] != caller["team_id"]:
            continue
        if deployment_id is not None and e["deployment_id"] != deployment_id:
            continue
        if ecosystem is not None and find_advisory(e["advisory_id"])["ecosystem"] != ecosystem:
            continue
        if after is not None and (e["deployment_id"], e["advisory_id"]) <= after:
            continue
        rows.append(e)
    rows.sort(key=lambda e: (e["deployment_id"], e["advisory_id"]))
    page = rows[:limit]
    day = STATE["day"]
    return 200, {
        "exposures": [exposure_view(e, day) for e in page],
        "has_more": len(rows) > limit,
    }


def handle_summary(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("ops",))
    params = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    as_of = as_of_param(params)
    with LOCK:
        check_as_of(as_of)
        if as_of is None:
            return summary_view()
        with as_of_view(as_of):
            return summary_view()


def summary_view():
    day = STATE["day"]
    open_count = 0
    overdue = 0
    exploited_open = 0
    risk = 0
    for e in STATE["exposures"]:
        d = find_deployment(e["deployment_id"])
        adv = find_advisory(e["advisory_id"])
        open_count += 1
        is_overdue = day > e["fix_by"]
        exploited = adv["exploited_day"] is not None
        overdue += 1 if is_overdue else 0
        exploited_open += 1 if exploited else 0
        weight = (
            d["criticality"]
            * adv["severity"]
            * (10 if exploited and adv["exploited_day"] <= day else 1)
            * (5 if is_overdue else 1)
        )
        risk += weight
    return 200, {
        "day": day,
        "open_exposures": open_count,
        "overdue": overdue,
        "exploited_open": exploited_open,
        "risk": risk,
    }


def plan_weight(d, adv, day, fix_by):
    exploited = adv["exploited_day"] is not None and adv["exploited_day"] <= day
    return (
        d["criticality"]
        * adv["severity"]
        * (10 if exploited else 1)
        * (5 if day > fix_by else 1)
    )


def frozen_on(d, day):
    for f in STATE["freezes"]:
        if f["deployment_id"] == d["deployment_id"] and f["from"] <= day <= f["until"]:
            return True
    return False


def running_state(d):
    return {(p["ecosystem"], p["package"]): p["version"] for p in d["packages"]}


def release_for(ecosystem, package, version):
    for rel in STATE["releases"]:
        if rel["ecosystem"] == ecosystem and rel["package"] == package and compare_versions(ecosystem, rel["version"], version) == 0:
            return rel
    return None


def rule3_holds(d, upgrades):
    state = running_state(d)
    state.update(upgrades)
    for (eco, pkg), ver in upgrades.items():
        rel = release_for(eco, pkg, ver)
        if rel is None:
            return False
        for req in rel["requires"]:
            key = (eco, req["package"])
            if key in state and not in_ranges(eco, state[key], [req["range"]]):
                return False
    for (eco, pkg), ver in upgrades.items():
        for (other_eco, other_pkg), other_ver in state.items():
            if other_eco != eco:
                continue
            rel = release_for(other_eco, other_pkg, other_ver)
            if rel is None:
                continue
            for req in rel["requires"]:
                if req["package"] == pkg and not in_ranges(eco, ver, [req["range"]]):
                    return False
    return True


def open_for(d):
    return [e for e in STATE["exposures"] if e["deployment_id"] == d["deployment_id"]]


def closed_by(d, upgrades):
    state = running_state(d)
    state.update(upgrades)
    closed = set()
    for e in open_for(d):
        adv = find_advisory(e["advisory_id"])
        key = (adv["ecosystem"], adv["package"])
        if key in state and not in_ranges(adv["ecosystem"], state[key], adv["ranges"]):
            closed.add(e["advisory_id"])
    return closed


def targets_for(d, eco, pkg, current):
    out = []
    for rel in STATE["releases"]:
        if rel["ecosystem"] != eco or rel["package"] != pkg or rel.get("yanked_day") is not None:
            continue
        if compare_versions(eco, rel["version"], current) > 0:
            out.append(rel["version"])
    out.sort(key=lambda v: version_key(eco, parse_version(eco, v)))
    return out


def plan_cost(chosen):
    groups = set()
    taken = 0
    for dep_id, up in chosen.items():
        for (eco, pkg), ver in up.items():
            if eco == "plain":
                taken += 1
            else:
                groups.add((eco, pkg, ver))
    return taken + len(groups)


def choose_upgrades(day, slots):
    if slots == 0:
        return []
    deployments = [
        d
        for d in sorted(STATE["deployments"], key=lambda x: x["deployment_id"])
        if day % 7 in d["windows"] and not frozen_on(d, day)
    ]
    by_id = {d["deployment_id"]: d for d in deployments}
    chosen = {d["deployment_id"]: {} for d in deployments}
    order = []

    def apply(dep_id, upgrades):
        for (eco, pkg), ver in upgrades.items():
            chosen[dep_id][(eco, pkg)] = ver
            order.append({"deployment_id": dep_id, "ecosystem": eco, "package": pkg, "version": ver})

    def weight_closed(d, closed):
        total = 0
        for adv_id in closed:
            e = next(x for x in open_for(d) if x["advisory_id"] == adv_id)
            total += plan_weight(d, find_advisory(adv_id), day, e["fix_by"])
        return total

    def walk():
        while True:
            best = None
            for dep_id, d in by_id.items():
                up = chosen[dep_id]
                state = running_state(d)
                for (eco, pkg), cur in sorted(state.items()):
                    if (eco, pkg) in up:
                        continue
                    own = [e for e in open_for(d) if find_advisory(e["advisory_id"])["ecosystem"] == eco and find_advisory(e["advisory_id"])["package"] == pkg]
                    if not own:
                        continue
                    for target in targets_for(d, eco, pkg, cur):
                        trial = dict(up)
                        trial[(eco, pkg)] = target
                        closed_now = closed_by(d, trial) - closed_by(d, up)
                        if not closed_now:
                            continue
                        if not rule3_holds(d, trial):
                            continue
                        staged = {k: dict(v) for k, v in chosen.items()}
                        staged[dep_id] = trial
                        if plan_cost(staged) > slots:
                            break
                        cand = (-weight_closed(d, closed_now), dep_id, eco, pkg, target)
                        if best is None or cand < best[0]:
                            best = (cand, dep_id, {(eco, pkg): target})
                        break
            if best is None:
                return
            apply(best[1], best[2])

    def fewest_set():
        exposures = []
        for d in deployments:
            for e in open_for(d):
                adv = find_advisory(e["advisory_id"])
                exposures.append((-plan_weight(d, adv, day, e["fix_by"]), d["deployment_id"], e["advisory_id"]))
        exposures.sort()
        for _, dep_id, adv_id in exposures:
            d = by_id[dep_id]
            up = chosen[dep_id]
            state = running_state(d)
            pkgs = [(k, targets_for(d, k[0], k[1], v)) for k, v in sorted(state.items()) if k not in up]
            pkgs = [(k, ts) for k, ts in pkgs if ts]
            best = None
            for size in range(1, len(pkgs) + 1):
                for combo in itertools.combinations(pkgs, size):
                    for picks in itertools.product(*[ts for _, ts in combo]):
                        trial_add = {k: picks[i] for i, (k, _) in enumerate(combo)}
                        trial = dict(up)
                        trial.update(trial_add)
                        if adv_id not in closed_by(d, trial):
                            continue
                        if adv_id in closed_by(d, up):
                            continue
                        if not rule3_holds(d, trial):
                            continue
                        staged = {k: dict(v) for k, v in chosen.items()}
                        staged[dep_id] = trial
                        cost = plan_cost(staged)
                        if cost > slots:
                            continue
                        cand = (size, cost, sorted(trial_add.items()))
                        if best is None or cand < best[0]:
                            best = (cand, trial_add)
            if best is not None:
                apply(dep_id, best[1])
                return True
        return False

    while True:
        walk()
        if not fewest_set():
            break
    return order


def handle_plan(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("ops",))
    body = read_json(handler)
    check_keys(body, ["day", "slots"], "plan")
    day = check_day(body["day"])
    slots = body["slots"]
    if not is_int(slots) or not 0 <= slots <= 1000:
        raise invalid("slots must be an integer from 0 to 1000")

    def produce():
        with LOCK:
            check_stale(day)
            if any(p["day"] == day for p in STATE["plans"]):
                raise ApiError(409, "already_planned", "a plan already exists for this day")
            upgrades = choose_upgrades(day, slots)
            STATE["day"] = day
            plan = {"day": day, "slots": slots, "upgrades": upgrades}
            STATE["plans"].append(plan)
            save_state(STATE)
            return 201, {"plan": json.loads(json.dumps(plan))}

    return idempotent(handler, caller, "/plans", body, produce)


def handle_freezes(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("team", "ops"))
    body = read_json(handler)
    check_keys(body, ["deployment_id", "from", "until", "day"], "freeze")
    deployment_id = check_id(body["deployment_id"], "deployment_id")
    day = check_day(body["day"])
    start = check_day(body["from"])
    until = check_day(body["until"])
    if start < day:
        raise invalid("from must be at least day")
    if until < start:
        raise invalid("until must be at least from")

    def produce():
        with LOCK:
            check_stale(day)
            d = visible_deployment(caller, deployment_id)
            STATE["day"] = day
            freeze = {"deployment_id": d["deployment_id"], "from": start, "until": until, "day": day}
            STATE["freezes"].append(freeze)
            save_state(STATE)
            return 201, {"freeze": dict(freeze)}

    return idempotent(handler, caller, "/freezes", body, produce)


ROUTES = {
    ("POST", "/plans"): handle_plan,
    ("GET", "/exposures"): handle_exposures,
    ("GET", "/summary"): handle_summary,
    ("POST", "/_test/reset"): handle_reset,
    ("GET", "/_test/export"): handle_export,
    ("POST", "/_test/import"): handle_import,
    ("POST", "/tokens"): handle_tokens,
    ("POST", "/releases"): handle_releases,
    ("POST", "/yanks"): handle_yanks,
    ("POST", "/freezes"): handle_freezes,
    ("POST", "/advisories"): handle_advisories,
    ("GET", "/advisories/{id}"): handle_get_advisory,
    ("POST", "/advisories/{id}/exploited"): handle_advisory_exploited,
    ("GET", "/deployments/{id}"): handle_get_deployment,
    ("POST", "/deployments/{id}/scans"): handle_scan,
    ("POST", "/deployments/{id}/changes"): handle_change,
}


def match_route(method, path):
    if (method, path) in ROUTES:
        return ROUTES[(method, path)], ()
    parts = path.split("/")
    if method == "GET" and len(parts) == 3 and parts[1] == "advisories":
        return ROUTES[("GET", "/advisories/{id}")], (parts[2],)
    if method == "POST" and len(parts) == 4 and parts[1] == "advisories" and parts[3] == "exploited":
        return ROUTES[("POST", "/advisories/{id}/exploited")], (parts[2],)
    if method == "GET" and len(parts) == 3 and parts[1] == "deployments":
        return ROUTES[("GET", "/deployments/{id}")], (parts[2],)
    if method == "POST" and len(parts) == 4 and parts[1] == "deployments" and parts[3] == "scans":
        return ROUTES[("POST", "/deployments/{id}/scans")], (parts[2],)
    if method == "POST" and len(parts) == 4 and parts[1] == "deployments" and parts[3] == "changes":
        return ROUTES[("POST", "/deployments/{id}/changes")], (parts[2],)
    return None, ()


DASHBOARD_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Exposure dashboard</title>
<style>
body { font-family: sans-serif; margin: 24px; color: #1d1d1d; }
label { display: inline-block; margin-right: 8px; }
button, select, input { font: inherit; padding: 4px 8px; margin: 4px 0; }
#dashboard-error { color: #a40000; font-weight: bold; margin: 12px 0; }
#summary { display: flex; gap: 16px; flex-wrap: wrap; margin: 16px 0; }
#summary span { background: #f1f1f1; padding: 8px 12px; border-radius: 4px; }
#exposures > div { display: flex; gap: 16px; border-bottom: 1px solid #ddd; padding: 6px 0; }
</style>
</head>
<body>
<h1>Exposure dashboard</h1>
<div>
<label>Ops token <input type="password" data-testid="dashboard-token" id="token" autocomplete="off"></label>
<button type="button" data-testid="dashboard-open" id="open">Open</button>
<button type="button" data-testid="dashboard-refresh" id="refresh">Refresh</button>
</div>
<p data-testid="dashboard-error" id="dashboard-error" role="alert" hidden></p>
<div id="panel" hidden>
<div id="summary"></div>
<label>Ecosystem
<select data-testid="exposures-ecosystem" id="ecosystem">
<option value="">every ecosystem</option>
<option value="plain">plain</option>
<option value="wren">wren</option>
<option value="heron">heron</option>
<option value="crane">crane</option>
</select>
</label>
<div data-testid="exposures" id="exposures"></div>
</div>
<script>
const $ = (id) => document.getElementById(id);

function el(tag, testid, text) {
  const node = document.createElement(tag);
  if (testid) node.setAttribute('data-testid', testid);
  if (text !== undefined) node.textContent = text;
  return node;
}

function clearFleet() {
  $('summary').replaceChildren();
  $('exposures').replaceChildren();
  $('panel').hidden = true;
}

function renderSummary(s) {
  const items = [
    ['summary-day', s.day],
    ['summary-open-exposures', s.open_exposures],
    ['summary-overdue', s.overdue],
    ['summary-exploited-open', s.exploited_open],
    ['summary-risk', s.risk],
  ];
  $('summary').replaceChildren(...items.map(([testid, value]) => el('span', testid, String(value))));
}

function renderExposures(list) {
  const rows = list.slice(0, 50).map((e) => {
    const key = e.deployment_id + '/' + e.advisory_id;
    const state = e.exploited ? 'exploited' : (e.overdue ? 'overdue' : 'open');
    const row = el('div', 'exposure-' + key);
    row.append(
      el('span', 'exposure-' + key + '-package', e.ecosystem + ' ' + e.package),
      el('span', 'exposure-' + key + '-version', String(e.version)),
      el('span', 'exposure-' + key + '-due', String(e.fix_by)),
      el('span', 'exposure-' + key + '-state', state),
    );
    return row;
  });
  $('exposures').replaceChildren(...rows);
}

async function api(path, token) {
  const response = await fetch(path, { headers: { Authorization: 'Bearer ' + token } });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error((body.error && body.error.message) || 'request failed');
  return body;
}

async function load() {
  const token = $('token').value.trim();
  const ecosystem = $('ecosystem').value;
  const query = ecosystem ? '&ecosystem=' + encodeURIComponent(ecosystem) : '';
  $('dashboard-error').hidden = true;
  $('dashboard-error').textContent = '';
  try {
    const summary = await api('/summary', token);
    const exposures = await api('/exposures?limit=50' + query, token);
    renderSummary(summary);
    renderExposures(exposures.exposures);
    $('panel').hidden = false;
  } catch (err) {
    clearFleet();
    $('dashboard-error').textContent = 'The ops token is required to view the fleet.';
    $('dashboard-error').hidden = false;
  }
}

$('open').addEventListener('click', load);
$('refresh').addEventListener('click', load);
$('ecosystem').addEventListener('change', () => {
  if (!$('panel').hidden) load();
});
</script>
</body>
</html>
'''


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "exposure/1"

    def log_message(self, format, *args):
        pass

    def send_json(self, status, payload):
        data = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(status, STATUS_TEXT.get(status))
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def send_html(self, status, text):
        data = text.encode("utf-8")
        self.send_response(status, STATUS_TEXT.get(status))
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_envelope(self, status, code, message):
        self.send_json(status, {"error": {"code": code, "message": message}})

    def dispatch(self, method):
        path = urlsplit(self.path).path
        try:
            if method == "GET" and path == "/health":
                return self.send_json(200, {"status": "ok"})
            if method == "GET" and path == "/dashboard":
                return self.send_html(200, DASHBOARD_HTML)
            handler, args = match_route(method, path)
            if handler is None:
                if path.startswith("/_test/"):
                    raise ApiError(405, "method_not_allowed", "method not allowed")
                raise ApiError(404, "not_found", "no such route")
            status, payload = handler(self, *args)
            return self.send_json(status, payload)
        except ApiError as err:
            return self.send_error_envelope(err.status, err.code, err.message)
        except Exception:
            return self.send_error_envelope(500, "internal", "internal error")

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")


def main():
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
