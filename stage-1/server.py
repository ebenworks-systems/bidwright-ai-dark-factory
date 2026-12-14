import hmac
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(APP_DIR, "data"))
STATE_FILE = os.path.join(DATA_DIR, "state.json")

ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
LOCK = threading.Lock()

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
        "plans": [],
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


def handle_reset(handler):
    body = read_json(handler)
    new_state = validate_reset(body)
    with LOCK:
        STATE.clear()
        STATE.update(new_state)
        save_state(STATE)
    return 204, None


ROUTES = {
    ("POST", "/_test/reset"): handle_reset,
}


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
            handler = ROUTES.get((method, path))
            if handler is None:
                if method == "GET" and path.startswith("/_test/"):
                    raise ApiError(404, "not_found", "no such route")
                if path.startswith("/_test/"):
                    raise ApiError(405, "method_not_allowed", "method not allowed")
                raise ApiError(404, "not_found", "no such route")
            status, payload = handler(self)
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
