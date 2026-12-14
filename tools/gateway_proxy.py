#!/usr/bin/env python3
"""A local pass-through to an OpenAI-compatible model gateway that holds the API key.

The coding agents in a factory run shell commands, so anything in their environment can end
up in the room transcript. This proxy keeps the key out of their reach: the agents call
http://127.0.0.1:PORT/v1 with any placeholder key, and the proxy replaces the Authorization
header with the real key, which it reads from its own environment and never writes anywhere.

Environment:
  GATEWAY_BASE_URL   upstream base URL, for example https://models.example.com/v1
  GATEWAY_API_KEY    the key the upstream expects as a bearer token
  GATEWAY_COST_FIELD  optional: the name of a JSON field in the response that carries the cost
                     of a call (for example cost_usd); the proxy then logs a running total
                     (same as --cost-field); each cost line ends with the model the request named

Usage: python3 tools/gateway_proxy.py [--port 8787] [--cost-field NAME] [--null-temperature TEXT] [--usage-log FILE] [--retry N] [--header NAME:VALUE]

--retry N: when the upstream answers 429, 502, 503 or 504 before it has sent anything back, ask again up to N more times
(waits of 2, 4, 8, 16 s and then 30 s), so a short outage or a busy provider costs seconds and not the agent's own long
retry wait. Only the final answer reaches the agent. Each retry is one line in the error log.

--usage-log FILE: append one JSON line per answered call with the time, the model the request
named, the model that answered, the prompt, completion and cached token counts and the cost.
No prompt or answer text is written. tools/usage_json.py turns the file into a usage.json.

--null-temperature TEXT (repeatable): for a request whose "model" contains TEXT, send
"temperature": null. Some models refuse any temperature value, and a gateway may add its own
default when the field is missing, so only an explicit null leaves it unset.

Standard library only. Streaming responses (server-sent events) are passed through as they
arrive. Only paths under /v1/ are forwarded. No request body is logged, and no response body
except the first 300 characters of an error answer (status 400 and above), so that a run that
stalls shows why; the bearer key and anything shaped like a key is masked in that excerpt.
"""
import argparse
import datetime
import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailers", "transfer-encoding", "upgrade", "host", "content-length", "authorization",
    "accept-encoding",
}


def parse_usage(head, tail):
    """The answering model and token counts from the first and last bytes of a response.

    A streamed answer names its model in the first chunk and reports usage in the last one;
    a plain answer does both in one body. A figure that is not there is None.
    """
    first = head.decode("utf-8", "replace")
    last = tail.decode("utf-8", "replace")
    model = re.search(r'"model"\s*:\s*"([^"]{1,120})"', first)

    def last_int(name):
        found = re.findall(r'"%s"\s*:\s*(\d+)' % name, last)
        return int(found[-1]) if found else None

    return {"served": model.group(1) if model else None,
            "prompt_tokens": last_int("prompt_tokens"),
            "completion_tokens": last_int("completion_tokens"),
            "cached_tokens": last_int("cached_tokens"),
            "cache_write_tokens": last_int("cache_write_tokens")}


RETRY_WAITS = (2, 4, 8, 16, 30)
RETRY_STATUSES = (429, 502, 503, 504)
PATIENT_WAITS = (5, 10, 20, 30)


def wants_stream(body):
    """True when a request body asks for a streamed answer."""
    try:
        return bool(json.loads(body).get("stream")) if body else False
    except (ValueError, AttributeError):
        return False


def capture_failure(directory, status, body, keep=12):
    """Keep the request that got a server error, to replay it by hand; the newest `keep` files stay."""
    os.makedirs(directory, exist_ok=True)
    name = "%s-%d.json" % (time.strftime("%H%M%S"), status)
    with open(os.path.join(directory, name), "wb") as handle:
        handle.write(body)
    for old in sorted(os.listdir(directory))[:-keep]:
        os.remove(os.path.join(directory, old))


def make_handler(upstream_base, api_key, cost_field="", null_temperature=(), usage_log="", retries=0, wait=time.sleep,
                 extra_headers=(), capture_dir="", patience=0, keepalive_s=10):
    parts = urllib.parse.urlsplit(upstream_base)
    scheme, host, base_path = parts.scheme, parts.netloc, parts.path.rstrip("/")
    spent = {"total": 0.0, "calls": 0}
    lock = threading.Lock()
    cost_pattern = re.compile(r'"%s"\s*:\s*([0-9.eE+-]+)' % re.escape(cost_field)) if cost_field else None

    def note_cost(tail):
        """Add the cost the upstream reports in the last bytes of a response, if it reports one."""
        if not cost_pattern:
            return None
        found = cost_pattern.findall(tail.decode("utf-8", "replace"))
        if not found:
            return None
        try:
            value = float(found[-1])
        except ValueError:
            return None
        with lock:
            spent["total"] += value
            spent["calls"] += 1
            return value, spent["total"], spent["calls"]

    def error_excerpt(raw, key):
        """The start of an error answer as one line, with the key and key-shaped words masked."""
        text = raw.decode("utf-8", "replace").replace(key, "***") if key else raw.decode("utf-8", "replace")
        text = re.sub(r"(?i)(bearer\s+|sk-|key[_-][0-9a-z]{6})[0-9a-z._-]{6,}", r"\1***", text)
        return " ".join(text.split())[:300]

    needles = tuple(text.lower() for text in null_temperature if text)

    def unset_temperature(body):
        """Return the body with "temperature": null when its model is on the list; else the body as it came."""
        if not needles or not body:
            return body
        try:
            data = json.loads(body)
        except ValueError:
            return body
        if not isinstance(data, dict) or not isinstance(data.get("model"), str):
            return body
        if not any(text in data["model"].lower() for text in needles):
            return body
        data["temperature"] = None
        return json.dumps(data).encode("utf-8")

    def request_model(body):
        """The "model" a request names, for the cost log; "unknown" when the body has none."""
        try:
            data = json.loads(body) if body else None
        except ValueError:
            return "unknown"
        if isinstance(data, dict) and isinstance(data.get("model"), str):
            return re.sub(r"[^A-Za-z0-9_.:/-]", "?", data["model"])[:80]
        return "unknown"

    def write_usage(model, head, tail, value):
        """Append one usage line for an answered call; nothing of the prompt or the answer."""
        if not usage_log:
            return
        line = dict(parse_usage(head, tail), requested=model, cost_usd=value,
                    t=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        with lock, open(usage_log, "a", encoding="utf-8") as out:
            out.write(json.dumps(line, sort_keys=True) + "\n")

    class Handler(BaseHTTPRequestHandler):
        server_version = "gateway-proxy/1"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

        def _forward(self):
            if not self.path.startswith("/v1/"):
                self.send_error(404, "only /v1/ is forwarded")
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            body = unset_temperature(body)
            model = request_model(body)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers["Authorization"] = "Bearer " + api_key
            headers["Accept-Encoding"] = "identity"
            present = {k.lower() for k in headers}
            for name, value in extra_headers:
                if name.lower() not in present:
                    headers[name] = value
            target = base_path + self.path[len("/v1"):]
            conn_class = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            conn = None

            def open_upstream():
                opened = conn_class(host, timeout=600)
                try:
                    opened.request(self.command, target, body=body, headers=headers)
                    return opened, opened.getresponse()
                except BaseException:
                    opened.close()
                    raise

            def keepalive():
                self.wfile.write(b": waiting\n\n")
                self.wfile.flush()

            def with_keepalive(call):
                """Run an upstream attempt while the client is kept alive with comment lines."""
                outcome = {}

                def run():
                    try:
                        outcome["value"] = call()
                    except BaseException as err:
                        outcome["error"] = err
                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                while worker.is_alive():
                    worker.join(keepalive_s)
                    if worker.is_alive():
                        keepalive()
                return outcome

            def pause(seconds):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    wait(min(keepalive_s, max(0.0, end - time.monotonic())))
                    keepalive()

            def stream_error(message, code):
                payload = json.dumps({"error": {"message": message, "type": "gateway_upstream_unavailable", "code": code}})
                self.wfile.write(("data: %s\n\ndata: [DONE]\n\n" % payload).encode())
                self.wfile.flush()

            streaming = patience > 0 and wants_stream(body)
            try:
                if streaming:
                    # Answer at once and keep the line alive while the upstream is asked again, so an outage of
                    # minutes does not end the agent's turn; the final failure goes out as a stream error event.
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    give_up = time.monotonic() + patience
                    attempt = 0
                    response = None
                    while True:
                        outcome = with_keepalive(open_upstream)
                        if "value" in outcome:
                            conn, response = outcome["value"]
                            if response.status not in RETRY_STATUSES:
                                break
                            reason = "status %d: %s" % (response.status, error_excerpt(response.read(300), api_key))
                            conn.close()
                            conn = None
                        else:
                            reason = "connection: %s" % type(outcome["error"]).__name__
                        sys.stderr.write("patient retry %d model %s %s\n" % (attempt + 1, model, reason))
                        if time.monotonic() >= give_up:
                            if capture_dir and body:
                                capture_failure(capture_dir, 503, body)
                            sys.stderr.write("error 503 model %s: gave up after the patience of %ds\n" % (model, patience))
                            stream_error("the upstream did not answer in time", 503)
                            return
                        pause(PATIENT_WAITS[min(attempt, len(PATIENT_WAITS) - 1)])
                        attempt += 1
                    if response.status >= 400:
                        text = response.read(2000)
                        sys.stderr.write("error %d model %s: %s\n" % (response.status, model, error_excerpt(text, api_key)))
                        try:
                            inner = json.loads(text).get("error")
                        except ValueError:
                            inner = None
                        self.wfile.write(("data: %s\n\ndata: [DONE]\n\n" % json.dumps(
                            {"error": inner or {"message": "the upstream refused the request", "code": response.status}})).encode())
                        self.wfile.flush()
                        return
                else:
                    conn = conn_class(host, timeout=600)
                    conn.request(self.command, target, body=body, headers=headers)
                    response = conn.getresponse()
                    for attempt in range(retries):
                        if response.status not in RETRY_STATUSES:
                            break
                        sys.stderr.write("retry %d status %d model %s: %s\n" % (
                            attempt + 1, response.status, model, error_excerpt(response.read(300), api_key)))
                        conn.close()
                        wait(RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)])
                        conn = conn_class(host, timeout=600)
                        conn.request(self.command, target, body=body, headers=headers)
                        response = conn.getresponse()
                    if capture_dir and response.status >= 500 and body:
                        capture_failure(capture_dir, response.status, body)
                    self.send_response(response.status)
                    for key, value in response.getheaders():
                        if key.lower() not in HOP_BY_HOP:
                            self.send_header(key, value)
                    self.send_header("Connection", "close")
                    self.end_headers()
                tail = b""
                first = b""
                head = b""
                while True:
                    chunk = response.read1(8192) if hasattr(response, "read1") else response.read(8192)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    tail = (tail + chunk)[-4096:]
                    if len(head) < 2048:
                        head += chunk[:2048 - len(head)]
                    if response.status >= 400 and len(first) < 300:
                        first += chunk[:300 - len(first)]
                if response.status >= 400:
                    sys.stderr.write("error %d model %s: %s\n" % (response.status, model, error_excerpt(first, api_key)))
                cost = note_cost(tail)
                if cost:
                    sys.stderr.write("cost %.6f total %.4f over %d calls model %s\n" % (cost + (model,)))
                if response.status < 400:
                    write_usage(model, head, tail, cost[0] if cost else None)
            except (OSError, http.client.HTTPException) as err:
                try:
                    if not streaming:
                        self.send_error(502, "upstream error: %s" % type(err).__name__)
                except OSError:
                    pass
            finally:
                if conn is not None:
                    conn.close()
            self.close_connection = True

        do_GET = do_POST = do_PUT = do_DELETE = _forward

    return Handler


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--cost-field", default=os.environ.get("GATEWAY_COST_FIELD", ""),
                        help="name of a JSON field in the response that carries the cost of a call; when set, a running total is logged")
    parser.add_argument("--null-temperature", action="append", default=[], metavar="TEXT",
                        help="send temperature null for any request whose model name contains TEXT (repeatable)")
    parser.add_argument("--retry", type=int, default=int(os.environ.get("GATEWAY_RETRY", "0")), metavar="N",
                        help="ask the upstream again up to N times when it answers 429, 502, 503 or 504 before sending anything back")
    parser.add_argument("--patience", type=int, default=int(os.environ.get("GATEWAY_PATIENCE", "0")), metavar="SECONDS",
                        help="for a streamed request, answer at once and keep the line alive with comment lines while the "
                             "upstream is asked again, for up to SECONDS; the last failure goes out as a stream error event")
    parser.add_argument("--header", action="append", default=[], metavar="NAME:VALUE",
                        help="add this header to every upstream request that does not already carry it (repeatable), "
                             "for example a longer time limit for slow answers to long prompts")
    parser.add_argument("--capture-failures", default="", metavar="DIR",
                        help="keep the request body of each call the upstream could not answer (the newest 12), for a replay")
    parser.add_argument("--usage-log", default=os.environ.get("GATEWAY_USAGE_LOG", ""), metavar="FILE",
                        help="append one JSON line of model and token counts per answered call (no text)")
    args = parser.parse_args(argv)
    base = os.environ.get("GATEWAY_BASE_URL", "")
    key = os.environ.get("GATEWAY_API_KEY", "")
    if not base or not key:
        print("set GATEWAY_BASE_URL and GATEWAY_API_KEY in the environment", file=sys.stderr)
        return 2
    server = ThreadingHTTPServer((args.host, args.port), make_handler(base, key, args.cost_field, tuple(args.null_temperature), args.usage_log, args.retry,
                                 extra_headers=tuple(h.split(":", 1) for h in args.header),
                                 capture_dir=args.capture_failures, patience=args.patience))
    print("gateway proxy listening on %s:%d, forwarding to %s" % (args.host, args.port, urllib.parse.urlsplit(base).netloc), file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
