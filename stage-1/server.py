import hmac
import json
import os
import re
import threading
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
        "exposures": [],
        "retired_tokens": [],
        "idempotency": {},
    }


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return empty_state()


def save_state(state):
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
STATE.setdefault("exposures", [])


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


def parse_version(value):
    if not isinstance(value, str):
        raise invalid("version must be a string")
    parts = value.split(".")
    if len(parts) != 3 or not all(VER_PART_RE.match(p) for p in parts):
        raise invalid("version must be MAJOR.MINOR.PATCH")
    return tuple(int(p) for p in parts)


def version_text(value):
    return ".".join(str(p) for p in value)


def check_version(value):
    parse_version(value)
    return value


def validate_range(item):
    check_keys(item, ["introduced", "fixed"], "range")
    intro = item["introduced"]
    fixed = item["fixed"]
    if intro is not None:
        check_version(intro)
    if fixed is not None:
        check_version(fixed)
    if intro is not None and fixed is not None:
        if not parse_version(intro) < parse_version(fixed):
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


LIST_KEYS = ("teams", "deployments", "callers", "releases", "advisories", "scans", "exposures", "plans", "retired_tokens")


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
        return 200, json.loads(json.dumps(STATE))


def handle_import(handler):
    body = validate_export(read_json(handler))
    with LOCK:
        STATE.clear()
        STATE.update(json.loads(json.dumps(body)))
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


def handle_releases(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("feed",))
    body = read_json(handler)
    check_keys(body, ["package", "version", "day"], "release")
    package = check_package(body["package"])
    check_version(body["version"])
    day = check_day(body["day"])

    def produce():
        with LOCK:
            check_stale(day)
            for r in STATE["releases"]:
                if r["package"] == package and r["version"] == body["version"]:
                    raise ApiError(409, "already_released", "package and version are already released")
            STATE["day"] = day
            release = {"package": package, "version": body["version"], "day": day}
            STATE["releases"].append(release)
            save_state(STATE)
            return 201, {"release": dict(release)}

    return idempotent(handler, caller, "/releases", body, produce)


def handle_advisories(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("feed",))
    body = read_json(handler)
    check_keys(
        body,
        ["advisory_id", "package", "ranges", "severity", "likelihood", "day"],
        "advisory",
    )
    advisory_id = check_id(body["advisory_id"], "advisory_id")
    package = check_package(body["package"])
    ranges = body["ranges"]
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 10:
        raise invalid("ranges must hold 1 to 10 ranges")
    ranges = [validate_range(r) for r in ranges]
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
                "package": package,
                "ranges": ranges,
                "severity": severity,
                "likelihood": likelihood,
                "published_day": day,
                "exploited_day": None,
            }
            STATE["advisories"].append(advisory)
            for d in STATE["deployments"]:
                sync_deployment(d, day)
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
        check_keys(item, ["package", "version"], "package")
        package = check_package(item["package"])
        check_version(item["version"])
        if package in seen:
            raise invalid("a package is listed twice")
        seen.add(package)
        checked.append({"package": package, "version": item["version"]})
    path = f"/deployments/{deployment_id}/scans"

    def produce():
        check_stale(day)
        released = {(r["package"], r["version"]) for r in STATE["releases"]}
        for item in checked:
            if (item["package"], item["version"]) not in released:
                raise ApiError(409, "unknown_release", "package and version are not released")
        d = find_deployment(deployment_id)
        STATE["day"] = day
        d["packages"] = sorted(checked, key=lambda p: p["package"])
        d["last_scan_day"] = day
        sync_deployment(d, day)
        refresh_exposures(d, day)
        save_state(STATE)
        return 200, {"deployment": deployment_view(d)}

    return idempotent(handler, caller, path, body, produce)


def handle_get_deployment(handler, deployment_id):
    caller = authenticate(handler.headers)
    require_kind(caller, ("team", "ops"))
    path_id(deployment_id)
    with LOCK:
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


def in_ranges(v, ranges):
    for r in ranges:
        intro, fixed = r["introduced"], r["fixed"]
        if intro is not None and v < parse_version(intro):
            continue
        if fixed is not None and not v < parse_version(fixed):
            continue
        return True
    return False


def running_version(d, package):
    for p in d["packages"]:
        if p["package"] == package:
            return p["version"]
    return None


def holds(d, adv):
    version = running_version(d, adv["package"])
    return version is not None and in_ranges(parse_version(version), adv["ranges"])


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


def exposure_view(e, day):
    adv = find_advisory(e["advisory_id"])
    return {
        "deployment_id": e["deployment_id"],
        "advisory_id": e["advisory_id"],
        "package": adv["package"],
        "version": running_version(find_deployment(e["deployment_id"]), adv["package"]),
        "opened_day": e["opened_day"],
        "fix_by": e["fix_by"],
        "exploited": adv["exploited_day"] is not None,
        "overdue": day > e["fix_by"],
    }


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
    with LOCK:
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
    with LOCK:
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


def choose_upgrades(day, slots):
    if slots == 0:
        return []
    candidates = []
    for d in sorted(STATE["deployments"], key=lambda x: x["deployment_id"]):
        if day % 7 not in d["windows"]:
            continue
        for running in sorted(d["packages"], key=lambda p: p["package"]):
            package = running["package"]
            current = parse_version(running["version"])
            open_here = []
            for e in STATE["exposures"]:
                if e["deployment_id"] != d["deployment_id"]:
                    continue
                adv = find_advisory(e["advisory_id"])
                if adv["package"] == package:
                    open_here.append((adv, e["fix_by"]))
            if not open_here:
                continue
            best = None
            for rel in STATE["releases"]:
                if rel["package"] != package:
                    continue
                target = parse_version(rel["version"])
                if not target > current:
                    continue
                closed = [
                    (adv, fix_by)
                    for adv, fix_by in open_here
                    if not in_ranges(target, adv["ranges"])
                ]
                if not closed:
                    continue
                score = sum(plan_weight(d, adv, day, fix_by) for adv, fix_by in closed)
                key = (-score, target)
                if best is None or key < best[0]:
                    best = (key, rel["version"])
            if best is not None:
                candidates.append((best[0][0], d["deployment_id"], package, best[1]))
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    return [
        {"deployment_id": dep, "package": pkg, "version": ver}
        for _, dep, pkg, ver in candidates[:slots]
    ]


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


def fix_days(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def version_in(version, ranges):
    v = parse_version(version)
    for r in ranges:
        lo = r["introduced"]
        hi = r["fixed"]
        if (lo is None or v >= parse_version(lo)) and (hi is None or v < parse_version(hi)):
            return True
    return False


def sync_deployment(d, day):
    running = {}
    for p in d["packages"]:
        for adv in STATE["advisories"]:
            if adv["package"] == p["package"] and version_in(p["version"], adv["ranges"]):
                running[adv["advisory_id"]] = (p["version"], adv)
    kept = []
    seen = set()
    for e in STATE["exposures"]:
        if e["deployment_id"] != d["deployment_id"]:
            kept.append(e)
        elif e["advisory_id"] in running:
            e["version"] = running[e["advisory_id"]][0]
            seen.add(e["advisory_id"])
            kept.append(e)
    for adv_id, (ver, adv) in running.items():
        if adv_id in seen:
            continue
        kept.append({
            "deployment_id": d["deployment_id"],
            "advisory_id": adv_id,
            "package": adv["package"],
            "version": ver,
            "opened_day": day,
            "fix_by": day + fix_days(adv["severity"]),
        })
    STATE["exposures"] = kept


def exposure_view(e, advs):
    adv = advs[e["advisory_id"]]
    return {
        "deployment_id": e["deployment_id"],
        "advisory_id": e["advisory_id"],
        "package": e["package"],
        "version": e["version"],
        "opened_day": e["opened_day"],
        "fix_by": e["fix_by"],
        "exploited": adv["exploited_day"] is not None,
        "overdue": STATE["day"] > e["fix_by"],
    }


def weight(e, day, deps, advs):
    crit = deps[e["deployment_id"]]["criticality"]
    adv = advs[e["advisory_id"]]
    mult = 10 if adv["exploited_day"] is not None and adv["exploited_day"] <= day else 1
    late = 5 if day > e["fix_by"] else 1
    return crit * adv["severity"] * mult * late


def parse_exposure_query(handler):
    params = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    for values in params.values():
        if len(values) > 1:
            raise invalid("query parameters must not repeat")
    limit = 100
    if "limit" in params:
        raw = params["limit"][0]
        if not re.fullmatch(r"[0-9]{1,4}", raw) or not 1 <= int(raw) <= 500:
            raise invalid("limit must be an integer from 1 to 500")
        limit = int(raw)
    after = None
    if "after" in params:
        parts = params["after"][0].split("/")
        if len(parts) != 2 or not all(ID_RE.match(p) for p in parts):
            raise invalid("after must be <deployment_id>/<advisory_id>")
        after = (parts[0], parts[1])
    deployment_id = params["deployment_id"][0] if "deployment_id" in params else None
    return deployment_id, limit, after


def handle_exposures(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("team", "ops"))
    deployment_id, limit, after = parse_exposure_query(handler)
    with LOCK:
        deps = {d["deployment_id"]: d for d in STATE["deployments"]}
        advs = {a["advisory_id"]: a for a in STATE["advisories"]}

        def visible(dep_id):
            if caller["kind"] == "ops":
                return True
            return deps[dep_id]["team_id"] == caller["team_id"]

        if deployment_id is not None:
            if deployment_id not in deps or not visible(deployment_id):
                raise ApiError(404, "not_found", "unknown deployment")
        rows = [e for e in STATE["exposures"] if visible(e["deployment_id"])]
        if deployment_id is not None:
            rows = [e for e in rows if e["deployment_id"] == deployment_id]
        rows.sort(key=lambda e: (e["deployment_id"], e["advisory_id"]))
        if after is not None:
            rows = [e for e in rows if (e["deployment_id"], e["advisory_id"]) > after]
        page = rows[:limit]
        return 200, {
            "exposures": [exposure_view(e, advs) for e in page],
            "has_more": len(rows) > limit,
        }


def handle_summary(handler):
    caller = authenticate(handler.headers)
    require_kind(caller, ("ops",))
    with LOCK:
        day = STATE["day"]
        deps = {d["deployment_id"]: d for d in STATE["deployments"]}
        advs = {a["advisory_id"]: a for a in STATE["advisories"]}
        open_rows = STATE["exposures"]
        return 200, {
            "day": day,
            "open_exposures": len(open_rows),
            "overdue": sum(1 for e in open_rows if day > e["fix_by"]),
            "exploited_open": sum(1 for e in open_rows if advs[e["advisory_id"]]["exploited_day"] is not None),
            "risk": sum(weight(e, day, deps, advs) for e in open_rows),
        }


ROUTES = {
    ("POST", "/plans"): handle_plan,
    ("GET", "/exposures"): handle_exposures,
    ("GET", "/summary"): handle_summary,
    ("POST", "/_test/reset"): handle_reset,
    ("GET", "/_test/export"): handle_export,
    ("POST", "/_test/import"): handle_import,
    ("POST", "/tokens"): handle_tokens,
    ("POST", "/releases"): handle_releases,
    ("POST", "/advisories"): handle_advisories,
    ("GET", "/advisories/{id}"): handle_get_advisory,
    ("POST", "/advisories/{id}/exploited"): handle_advisory_exploited,
    ("GET", "/deployments/{id}"): handle_get_deployment,
    ("POST", "/deployments/{id}/scans"): handle_scan,
    ("POST", "/deployments/{id}/changes"): handle_change,
    ("GET", "/exposures"): handle_exposures,
    ("GET", "/summary"): handle_summary,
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

    def send_error_envelope(self, status, code, message):
        self.send_json(status, {"error": {"code": code, "message": message}})

    def dispatch(self, method):
        path = urlsplit(self.path).path
        try:
            if method == "GET" and path == "/health":
                return self.send_json(200, {"status": "ok"})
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
