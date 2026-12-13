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

Usage: python3 tools/gateway_proxy.py [--port 8787] [--cost-field NAME] [--null-temperature TEXT]

--null-temperature TEXT (repeatable): for a request whose "model" contains TEXT, send
"temperature": null. Some models refuse any temperature value, and a gateway may add its own
default when the field is missing, so only an explicit null leaves it unset.

Standard library only. Streaming responses (server-sent events) are passed through as they
arrive. Only paths under /v1/ are forwarded. No request body is logged, and no response body
except the first 300 characters of an error answer (status 400 and above), so that a run that
stalls shows why; the bearer key and anything shaped like a key is masked in that excerpt.
"""
import argparse
import http.client
import json
import os
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailers", "transfer-encoding", "upgrade", "host", "content-length", "authorization",
    "accept-encoding",
}


def make_handler(upstream_base, api_key, cost_field="", null_temperature=()):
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
            target = base_path + self.path[len("/v1"):]
            conn_class = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            conn = conn_class(host, timeout=600)
            try:
                conn.request(self.command, target, body=body, headers=headers)
                response = conn.getresponse()
                self.send_response(response.status)
                for key, value in response.getheaders():
                    if key.lower() not in HOP_BY_HOP:
                        self.send_header(key, value)
                self.send_header("Connection", "close")
                self.end_headers()
                tail = b""
                first = b""
                while True:
                    chunk = response.read1(8192) if hasattr(response, "read1") else response.read(8192)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    tail = (tail + chunk)[-4096:]
                    if response.status >= 400 and len(first) < 300:
                        first += chunk[:300 - len(first)]
                if response.status >= 400:
                    sys.stderr.write("error %d model %s: %s\n" % (response.status, model, error_excerpt(first, api_key)))
                cost = note_cost(tail)
                if cost:
                    sys.stderr.write("cost %.6f total %.4f over %d calls model %s\n" % (cost + (model,)))
            except (OSError, http.client.HTTPException) as err:
                try:
                    self.send_error(502, "upstream error: %s" % type(err).__name__)
                except OSError:
                    pass
            finally:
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
    args = parser.parse_args(argv)
    base = os.environ.get("GATEWAY_BASE_URL", "")
    key = os.environ.get("GATEWAY_API_KEY", "")
    if not base or not key:
        print("set GATEWAY_BASE_URL and GATEWAY_API_KEY in the environment", file=sys.stderr)
        return 2
    server = ThreadingHTTPServer((args.host, args.port), make_handler(base, key, args.cost_field, tuple(args.null_temperature)))
    print("gateway proxy listening on %s:%d, forwarding to %s" % (args.host, args.port, urllib.parse.urlsplit(base).netloc), file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
